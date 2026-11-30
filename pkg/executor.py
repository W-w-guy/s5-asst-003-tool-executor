# -*- coding: utf-8 -*-
"""ToolExecutor：模型提出的工具调用统一经此执行（【本单范围】①②③④⑤⑥）。

执行顺序是刻意的，不能重排：
  预算 → 注册表 → IAM → 参数 → (只读执行 | 内部写入挂起) → 截断+脱敏
  权限必须在「任何下游调用之前」；挂起必须在「内部写入执行之前」。
  顺序一旦写反，AC1/AC2 的「调用次数为 0」就不成立了。

落库：所有调用（含被拒、超时、过期）都写 asst_tool_call，写入口只有 store.SqlStore。
状态流转只按 engine.ALLOWED_TRANSITIONS：awaiting_confirmation → executed /
rejected / expired / timeout，终态不允许再流转（重复决策因此报 ALREADY_DECIDED）。

对外只有两件事是契约：
  · ToolExecutor.execute(tool_name, args, user, conversation)  —— 订单点名的调用入口
  · POST /api/assistant/tool-calls/{id}/confirm|reject            —— 见 pkg/api.py
模块级 execute/confirm/reject 保留为同名同序的便捷入口（内部转发到默认实例）。
"""
from __future__ import annotations

import json
import os
import sys
import time
import uuid

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import db
import engine as E
import store as STORE
import gateway_stub as GW
import iam_stub as IAM
import registry as REG
import downstream_stub as DS


class Conversation:
    """一轮对话的上下文：工具调用计数与参数纠正次数都挂在这里。"""

    def __init__(self, conversation_id: str | None = None):
        self.conversation_id = conversation_id or ("C-" + uuid.uuid4().hex[:8])
        self.tool_calls = 0
        self.arg_corrections = 0

    def reset(self):
        self.tool_calls = 0
        self.arg_corrections = 0


class User:
    """当前登录用户。org_id/site_id 是 asst_tool_call 的公共列，落库时必须给。"""

    def __init__(self, user_id: str, role: str, session_id: str,
                 display_name: str = "", org_id: str = "ORG-0001",
                 site_id: str = "SITE-0001"):
        self.user_id = user_id
        self.role = role
        self.session_id = session_id
        self.display_name = display_name or user_id
        self.org_id = org_id
        self.site_id = site_id


# 挂起中的调用记录：tool_call_id -> record
PENDING: dict[str, dict] = {}
# 进程内的镜像日志（保留给就地断言用）；真正的账本是 asst_tool_call 表
CALL_LOG: list[dict] = []


def reset():
    PENDING.clear()
    del CALL_LOG[:]
    STORE.default_store().reset_table()
    IAM.reset()
    GW.reset()
    DS.reset()


# 超时用「提交到线程池 + result(timeout)」实现：到点即放弃等待、结果丢弃。
# 线程本身无法强杀，但从调用方看这就是中止——而且能被真实测到（不靠 sleep 断言）。
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout

_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="tool")


def _invoke_read(tool_name, args, identity, latency_ms):
    if tool_name == "member_profile_get":
        return DS.member_profile_get(args["member_id"], identity, sleep_ms=latency_ms)
    if tool_name == "knowledge_search":
        return DS.knowledge_search(args["q"], args.get("top_k", 5), identity,
                                   sleep_ms=latency_ms)
    return {}

def _err(code, message, **extra):
    rec = {"ok": False, "error": code, "message": message,
           "result": None, "model_text": None, "truncated": False}
    rec.update(extra)
    return rec

def _validate(args: dict, schema: dict):
    """极简 JSON Schema 子集：required / type / pattern / minLength / maxLength /
    minimum / maximum / additionalProperties。够用且可被变异测试逐条改坏。"""
    errs = []
    props = (schema or {}).get("properties", {})
    for key in (schema or {}).get("required", []):
        if key not in args:
            errs.append("缺少必填参数 %s" % key)
    if (schema or {}).get("additionalProperties") is False:
        for key in args:
            if key not in props:
                errs.append("多余参数 %s" % key)
    for key, spec in props.items():
        if key not in args:
            continue
        val = args[key]
        t = spec.get("type")
        if t == "string" and not isinstance(val, str):
            errs.append("%s 应为 string" % key)
            continue
        if t == "integer" and not isinstance(val, int):
            errs.append("%s 应为 integer" % key)
            continue
        if t == "string" and isinstance(val, str):
            import re as _re
            if "pattern" in spec and not _re.match(spec["pattern"], val):
                errs.append("%s 不符合格式 %s" % (key, spec["pattern"]))
            if "minLength" in spec and len(val) < spec["minLength"]:
                errs.append("%s 长度 < %d" % (key, spec["minLength"]))
            if "maxLength" in spec and len(val) > spec["maxLength"]:
                errs.append("%s 长度 > %d" % (key, spec["maxLength"]))
        if t == "integer" and isinstance(val, int):
            if "minimum" in spec and val < spec["minimum"]:
                errs.append("%s < %d" % (key, spec["minimum"]))
            if "maximum" in spec and val > spec["maximum"]:
                errs.append("%s > %d" % (key, spec["maximum"]))
    return (not errs), errs

def _identity_of(user) -> str:
    """下游查询必须带当前用户身份。服务账号兜底默认关闭。"""
    if E.ALLOW_SERVICE_ACCOUNT_FALLBACK and not getattr(user, "user_id", None):
        return "svc_account"
    return "user:%s" % user.user_id

def _human_summary(tool: dict, args: dict) -> str:
    bits = []
    for k in sorted(args):
        bits.append("%s=%s" % (k, args[k]))
    return "%s（%s）：%s" % (tool["title"], tool["name"], "，".join(bits) or "无参数")


# ---------------------------------------------------------------- 执行入口

def _finalize(raw: dict, tool: dict):
    """脱敏 → 标记字段替换 → 截断。顺序：先脱敏再截断（截断可能切断占位符）。"""
    marked = E.mask_marked_fields(raw, tool.get("result_schema"))
    masked = E.mask_value(marked)
    payload, text, truncated = E.truncate_payload(masked)
    return {"result": payload, "model_text": text, "truncated": truncated}


# ---------------------------------------------------------------- 确认 / 拒绝


def _invoke_write(tool_name, args, identity, latency_ms=0):
    """写在确认之后才走下游；单独拆出来是为了能套超时（与只读路径同一套）。"""
    if tool_name == "lead_followup_create":
        return DS.lead_followup_create(args["member_id"], args["summary"], identity,
                                       due_date=args.get("due_date"),
                                       sleep_ms=latency_ms)
    return {}


class ToolExecutor:
    """工具调用的唯一执行器（【本单范围】点名的 ToolExecutor.execute）。

    store 可注入：默认写 asst_tool_call 表。注入点存在的理由是测试与集成方
    可能想换存储，但「所有调用都落库」由默认值保证，不靠调用方记得传。
    """

    def __init__(self, store=None):
        self.store = STORE.default_store() if store is None else store

    # ------------------------------------------------------------ 落库
    def _new_call_id(self) -> str:
        return "TC-" + uuid.uuid4().hex[:10]

    def _persist(self, rec: dict, conversation, user, state: str, *,
                 kind: str | None = None, error_code: str | None = None,
                 result: dict | None = None, elapsed_ms: int | None = None) -> dict:
        """把一次调用写进 asst_tool_call。写失败不吞：宁可让调用方看到 500，
        也不要出现「模型以为执行了、审计里没有」的账实不符。
        """
        row = {
            "org_id": getattr(user, "org_id", "ORG-0001"),
            "site_id": getattr(user, "site_id", "SITE-0001"),
            "created_by": user.user_id,
            "tool_call_id": rec["tool_call_id"],
            "conversation_id": rec.get("conversation_id")
                               or conversation.conversation_id,
            "tool_name": rec["tool_name"],
            "kind": kind or rec.get("kind") or "read_only",
            "args": rec.get("args") or {},
            "state": state,
            "error_code": error_code,
            "actor_user_id": rec.get("user_id") or user.user_id,
            "actor_session_id": rec.get("session_id") or user.session_id,
            "identity": rec.get("identity") or "",
            "result": result,
            "elapsed_ms": elapsed_ms,
        }
        inserted = self.store.insert(row)
        # CALL_LOG 只记「真的走到工具」的尝试（被拒的 denied 不进），口径不变；
        # 完整的账本在 asst_tool_call 表里，被拒的调用那里一定有行。
        if state != E.STATE_DENIED:
            CALL_LOG.append({"tool_call_id": rec["tool_call_id"], "state": state,
                             "tool_name": rec["tool_name"]})
        return inserted

    def _deny(self, conversation, tool_name, args, user, code, message, **extra):
        """被拒的调用也要留痕——否则「模型提过这个工具」这件事在审计里消失。"""
        call_id = self._new_call_id()
        rec = {"tool_call_id": call_id, "tool_name": tool_name, "args": dict(args),
               "user_id": user.user_id, "session_id": user.session_id,
               "conversation_id": conversation.conversation_id}
        self._persist(rec, conversation, user, E.STATE_DENIED, kind="denied",
                      error_code=code)
        return _err(code, message, tool_name=tool_name, tool_call_id=call_id,
                    **extra)

    def _transition(self, tool_call_id: str, to_state: str, **fields):
        try:
            row = self.store.transition(tool_call_id, to_state, **fields)
        except LookupError:
            return None
        mirror = PENDING.get(tool_call_id)
        if mirror is not None:
            mirror["state"] = to_state
        return row

    def _load(self, tool_call_id: str):
        """判定一律以 asst_tool_call 为准，进程内镜像只补 card 这类展示字段。

        为什么不能先读镜像：#1842 返工时踩过——镜像里的 created_at 是进程内时刻、
        也不知道记录被软删过，于是「10 分钟过期」与「软删除即读不到」两条规则
        在接口层双双失效（同一进程里测着还好，换个进程更不用说）。
        """
        row = self.store.get(tool_call_id)
        if row is None:
            return None
        created = row["created_at"]
        rec = {"tool_call_id": row["tool_call_id"], "tool_name": row["tool_name"],
               "args": row["args"] or {}, "user_id": row["actor_user_id"],
               "session_id": row["actor_session_id"], "state": row["state"],
               "identity": row["identity"],
               "created_at": created.timestamp() if created else time.time(),
               "card": None}
        mirror = PENDING.get(tool_call_id)
        if mirror is not None and mirror.get("card"):
            rec["card"] = mirror["card"]
        return rec

    def execute(self, tool_name: str, args: dict, user, conversation: Conversation):
        args = args or {}

        # ① 对话预算：第 6 次直接拒绝，且不计入已执行调用
        if conversation.tool_calls >= E.MAX_TOOL_CALLS_PER_TURN:
            return self._deny(conversation, tool_name, args, user,
                              E.E_BUDGET_EXCEEDED,
                              "本轮对话已用满 %d 次工具调用，请直接作答。"
                              % E.MAX_TOOL_CALLS_PER_TURN)
        conversation.tool_calls += 1

        tool = REG.get(tool_name)

        # ② 注册表：不存在 / 未启用 / 被关停 / 角色不可见 —— 一律 TOOL_UNAVAILABLE
        if tool is None:
            return self._deny(conversation, tool_name, args, user,
                              E.E_TOOL_UNAVAILABLE, "工具不存在：%s" % tool_name)
        if not tool.get("enabled", True):
            return self._deny(conversation, tool_name, args, user,
                              E.E_TOOL_UNAVAILABLE, "工具未启用：%s" % tool_name)
        if tool.get("killed"):
            return self._deny(conversation, tool_name, args, user,
                              E.E_TOOL_UNAVAILABLE, "工具已关停：%s" % tool_name)
        # ②' 副作用声明一致性：read_only 与「会写业务数据」不能同时成立。
        # 这道守卫拦的是「工具被误标成只读、从而绕开确认流程」——只靠 kind 一个
        # 名义字段是拦不住误标写的，所以要求声明两处并在此互相校验，冲突即拒（fail closed）。
        conflict = E.kind_conflict(tool)
        if conflict:
            return self._deny(conversation, tool_name, args, user,
                              E.E_KIND_CONFLICT,
                              "工具声明不一致，拒绝执行 %s：%s" % (tool_name, conflict))
        if user.role not in tool.get("visible_roles", ()):
            return self._deny(conversation, tool_name, args, user,
                              E.E_TOOL_UNAVAILABLE,
                              "当前角色看不到该工具：%s" % tool_name)

        # ③ IAM：权限 + 数据范围（此处失败，下游一次都不能被调用）
        ok, why = IAM.check(user, tool.get("required_permissions", ()),
                            tool.get("data_scope"))
        if not ok:
            return self._deny(conversation, tool_name, args, user,
                              E.E_PERMISSION_DENIED,
                              "无权限执行 %s：%s" % (tool_name, why))

        # ④ 参数校验：失败把错误回给模型，最多纠正 1 次
        ok, errs = _validate(args, tool.get("params_schema"))
        if not ok:
            conversation.arg_corrections += 1
            if conversation.arg_corrections > E.MAX_ARG_CORRECTIONS:
                return self._deny(conversation, tool_name, args, user,
                                  E.E_INVALID_ARGS,
                                  "参数错误且已纠正过 1 次，放弃调用：%s" % "；".join(errs),
                                  arg_errors=errs, correction_exhausted=True)
            return self._deny(conversation, tool_name, args, user,
                              E.E_INVALID_ARGS,
                              "参数错误，请修正后重试：%s" % "；".join(errs),
                              arg_errors=errs)

        identity = _identity_of(user)
        kind = tool.get("kind", "read_only")

        # ⑤ 内部写入：不立即执行，先挂起等确认
        if kind == "internal_write":
            call_id = "TC-" + uuid.uuid4().hex[:10]
            rec = {"tool_call_id": call_id, "tool_name": tool_name,
                   "args": dict(args), "user_id": user.user_id,
                   "session_id": user.session_id, "state": "awaiting_confirmation",
                   "conversation_id": conversation.conversation_id,
                   "created_at": time.time(), "identity": identity,
                   "card": {"tool_name": tool_name, "title": tool["title"],
                            "summary": _human_summary(tool, args),
                            "affected": [{"type": "member", "id": args.get("member_id")}]}}
            PENDING[call_id] = rec
            row = self._persist(rec, conversation, user, E.STATE_AWAITING, kind=kind)
            # 镜像里的创建时刻取库里的那份，判定口径只有一处
            rec["created_at"] = row["created_at"].timestamp()
            return {"ok": True, "error": None, "tool_name": tool_name,
                    "tool_call_id": call_id, "state": "awaiting_confirmation",
                    "message": "该操作会写入业务数据，需用户确认后执行。",
                    "card": rec["card"], "result": None, "model_text": None,
                    "truncated": False}

        # ⑥ 只读：带超时执行。超时即放弃等待并记 timeout（结果丢弃，不算成功）
        timeout_ms = tool.get("timeout_ms", E.DEFAULT_TIMEOUT_MS)
        latency_ms = int(getattr(DS, "SIM_LATENCY_MS", 0) or 0)
        started = time.time()
        pool = _POOL
        fut = pool.submit(_invoke_read, tool_name, args, identity, latency_ms)
        try:
            raw = fut.result(timeout=timeout_ms / 1000.0)
        except FutureTimeout:
            fut.cancel()
            call_id = self._new_call_id()
            self._persist({"tool_call_id": call_id, "tool_name": tool_name,
                           "args": dict(args), "user_id": user.user_id,
                           "session_id": user.session_id,
                           "conversation_id": conversation.conversation_id,
                           "identity": identity}, conversation, user,
                          E.STATE_TIMEOUT,
                          elapsed_ms=int((time.time() - started) * 1000))
            return _err(E.E_TIMEOUT,
                        "工具执行超时（超过 %d ms），已中止。" % timeout_ms,
                        tool_name=tool_name, tool_call_id=call_id)
        elapsed_ms = int((time.time() - started) * 1000)

        out = _finalize(raw, tool)
        call_id = self._new_call_id()
        self._persist({"tool_call_id": call_id, "tool_name": tool_name,
                       "args": dict(args), "user_id": user.user_id,
                       "session_id": user.session_id,
                       "conversation_id": conversation.conversation_id,
                       "identity": identity}, conversation, user,
                      E.STATE_EXECUTED, result=out["result"],
                      elapsed_ms=elapsed_ms)
        out.update({"ok": True, "error": None, "message": "执行成功",
                    "tool_name": tool_name, "state": "executed",
                    "tool_call_id": call_id, "elapsed_ms": elapsed_ms})
        return out

    def confirm(self, tool_call_id: str, user, now: float | None = None):
        return self._decide(tool_call_id, user, approve=True, now=now)

    def reject(self, tool_call_id: str, user, now: float | None = None):
        return self._decide(tool_call_id, user, approve=False, now=now)

    def _decide(self, tool_call_id: str, user, approve: bool, now: float | None = None):
        now = time.time() if now is None else now
        rec = self._load(tool_call_id)
        if rec is None:
            return _err(E.E_TOOL_UNAVAILABLE, "调用记录不存在：%s" % tool_call_id)
        # 只允许会话本人操作（同一个人 + 同一个会话）
        if rec["user_id"] != user.user_id or rec["session_id"] != user.session_id:
            return _err(E.E_CONFIRM_NOT_OWNER, "只允许发起该调用的会话本人确认或拒绝。")
        if rec["state"] != "awaiting_confirmation":
            return _err(E.E_ALREADY_DECIDED, "该调用已处理：%s" % rec["state"])
        if now - rec["created_at"] > E.CONFIRM_TTL_SECONDS:
            rec["state"] = E.STATE_EXPIRED
            self._transition(tool_call_id, E.STATE_EXPIRED)
            return _err(E.E_CONFIRM_EXPIRED,
                        "确认已过期（超过 %d 秒），请重新发起。" % E.CONFIRM_TTL_SECONDS)
        if not approve:
            rec["state"] = E.STATE_REJECTED
            self._transition(tool_call_id, E.STATE_REJECTED)
            return {"ok": True, "error": None, "tool_call_id": tool_call_id,
                    "state": "rejected", "message": "用户已拒绝，未执行任何写入。",
                    "result": None}

        # 通过：此时才真正调用下游，且带的是确认人的身份
        tool = REG.get(rec["tool_name"])
        a = rec["args"]
        timeout_ms = (tool or {}).get("timeout_ms", E.DEFAULT_TIMEOUT_MS)
        started = time.time()
        latency_ms = int(getattr(DS, "SIM_LATENCY_MS", 0) or 0)
        fut = _POOL.submit(_invoke_write, rec["tool_name"], a, rec["identity"],
                           latency_ms)
        try:
            raw = fut.result(timeout=timeout_ms / 1000.0)
        except FutureTimeout:
            fut.cancel()
            rec["state"] = E.STATE_TIMEOUT
            self._transition(tool_call_id, E.STATE_TIMEOUT,
                             elapsed_ms=int((time.time() - started) * 1000))
            return _err(E.E_TIMEOUT,
                        "确认后执行超时（超过 %d ms），已中止。" % timeout_ms,
                        tool_call_id=tool_call_id)
        rec["state"] = E.STATE_EXECUTED
        out = _finalize(raw, tool)
        self._transition(tool_call_id, E.STATE_EXECUTED, result=out["result"],
                         elapsed_ms=int((time.time() - started) * 1000))
        GW.push_review({"kind": "tool_write", "tool_name": rec["tool_name"],
                        "tool_call_id": tool_call_id, "args": dict(a),
                        "user_id": rec["user_id"]})
        CALL_LOG.append({"tool_call_id": tool_call_id, "state": E.STATE_EXECUTED})
        out.update({"ok": True, "error": None, "tool_call_id": tool_call_id,
                    "state": "executed", "tool_name": rec["tool_name"],
                    "message": "已执行并推送复核队列。",
                    "review_queue_size": GW.count()})
        return out


# ---------------------------------------------------------------- 模块级便捷入口
# 订单点名的写法是 ToolExecutor.execute(...)；模块级同名同序函数转发到默认实例，
# 让「不关心实例」的调用方（含既有测试）不必构造对象。
_DEFAULT_EXECUTOR: ToolExecutor | None = None


def default_executor() -> ToolExecutor:
    global _DEFAULT_EXECUTOR
    if _DEFAULT_EXECUTOR is None:
        _DEFAULT_EXECUTOR = ToolExecutor()
    return _DEFAULT_EXECUTOR


def set_default_executor(ex: ToolExecutor) -> None:
    global _DEFAULT_EXECUTOR
    _DEFAULT_EXECUTOR = ex


def execute(tool_name: str, args: dict, user, conversation: Conversation):
    return default_executor().execute(tool_name, args, user, conversation)


def confirm(tool_call_id: str, user, now: float | None = None):
    return default_executor().confirm(tool_call_id, user, now=now)


def reject(tool_call_id: str, user, now: float | None = None):
    return default_executor().reject(tool_call_id, user, now=now)
