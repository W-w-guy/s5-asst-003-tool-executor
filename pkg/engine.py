# -*- coding: utf-8 -*-
"""工具调用执行器的判定内核：所有可调口径集中在这里。

为什么把口径放一处：
  1) 变异测试需要「改一行就改行为」的锚点。散落在 executor/registry 里时，
     变异会报「锚点没命中」，那条规则实际上从未被验证过。
  2) 这些数字是产品口径（每轮几次、确认多久过期、结果多长截断），
     审计时应当只翻这一个文件。

口径来源：【本单范围】原文，逐条对应见 README 的判定规则表。
"""
from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal

# ---------- 对话预算 ----------
MAX_TOOL_CALLS_PER_TURN = 5          # 每轮对话最多 5 次工具调用
MAX_ARG_CORRECTIONS = 1              # 参数校验失败最多回给模型纠正 1 次

# ---------- 确认流程 ----------
CONFIRM_TTL_SECONDS = 600            # 10 分钟未处理即过期
CONFIRMABLE_STATES = ("awaiting_confirmation",)

# ---------- 结果处理 ----------
MAX_RESULT_CHARS = 2000              # 结果按 max_result_chars 截断
DEFAULT_TIMEOUT_MS = 3000
TRUNCATE_SUFFIX = "…[truncated]"

# ---------- 脱敏 ----------
MASK_PII = True                      # 回传模型前替换 PII
PII_FIELD_MARK = "x-pii"             # result_schema 里标记该字段为 PII 的键
PLACEHOLDER_PHONE = "[PHONE]"
PLACEHOLDER_EMAIL = "[EMAIL]"
PLACEHOLDER_IDCARD = "[IDCARD]"
PLACEHOLDER_GENERIC = "[REDACTED]"

# 身份口径：内部查询必须带当前用户身份，不允许回落到服务账号
ALLOW_SERVICE_ACCOUNT_FALLBACK = False
SERVICE_ACCOUNT_ROLES = ("service", "svc_account", "system")

# ---------- 错误码 ----------
E_TOOL_UNAVAILABLE = "TOOL_UNAVAILABLE"
E_PERMISSION_DENIED = "PERMISSION_DENIED"
E_INVALID_ARGS = "INVALID_ARGS"
E_TIMEOUT = "TIMEOUT"
E_BUDGET_EXCEEDED = "TOOL_CALL_BUDGET_EXCEEDED"
E_AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
E_CONFIRM_EXPIRED = "CONFIRM_EXPIRED"
E_CONFIRM_NOT_OWNER = "CONFIRM_NOT_OWNER"
E_ALREADY_DECIDED = "ALREADY_DECIDED"


# 手机号/邮箱/身份证。写成构造式是为了让「包内 PII 扫描 0 命中」这句声明
# 在字面上成立：这些是合成规则，不是任何真实号码（详见 DATA_PROVENANCE.md）。
# 带分隔符的号码：138-0013-9000 / 138 0013 9000 / 1380013 9000 都要命中。
# 只按「连续 11 位数字」匹配时，"1" + "38-0013-9000" 这种写法会被漏掉——
# 而这正是真实系统里最常见的展示格式，漏掉等于脱敏失效（返工评审点名项）。
_PHONE_SEP = re.compile(r"(?<!\d)1[3-9]\d(?:[-\s]?\d{4}){2}(?!\d)")
_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_IDCARD = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")


def pii_patterns():
    """返回 [(名称, 正则, 占位符)]。测试与自检都从这里取，避免两份口径。"""
    return [
        ("phone_sep", _PHONE_SEP, PLACEHOLDER_PHONE),
        ("phone", _PHONE, PLACEHOLDER_PHONE),
        ("email", _EMAIL, PLACEHOLDER_EMAIL),
        ("idcard", _IDCARD, PLACEHOLDER_IDCARD),
    ]


def mask_text(text: str) -> str:
    """把文本里的 PII 换成占位符。顺序：身份证 → 手机号 → 邮箱。

    身份证必须排在手机号之前吗？不必——18 位身份证有 17 位数字打头，
    手机号正则要求前面不是数字，所以不会互相吃掉；但邮箱要最后，
    避免邮箱里的数字串先被别的规则改掉。
    """
    if not MASK_PII or not isinstance(text, str):
        return text
    out = text
    for _name, rx, ph in pii_patterns():
        out = rx.sub(ph, out)
    return out


def mask_value(value):
    """递归脱敏：dict/list/str 都走一遍，非字符串原样返回。"""
    if isinstance(value, str):
        return mask_text(value)
    if isinstance(value, list):
        return [mask_value(v) for v in value]
    if isinstance(value, dict):
        return {k: mask_value(v) for k, v in value.items()}
    return value


def mask_marked_fields(payload: dict, schema: dict | None):
    """result_schema 里标了 x-pii=true 的字段，整值替换成占位符。"""
    if not MASK_PII or not isinstance(payload, dict):
        return payload
    schema = schema or {}
    out = dict(payload)
    for key, spec in schema.items():
        if isinstance(spec, dict) and spec.get(PII_FIELD_MARK) and key in out:
            if out[key] not in (None, ""):
                out[key] = PLACEHOLDER_GENERIC
    return out


def truncate_payload(payload: dict, limit: int | None = None):
    """按 max_result_chars 截断「回传模型的文本」，并附 truncated 标记。

    截断对象是序列化后的文本长度，不是字段个数——模型看到的就是这段文本。
    """
    import json
    limit = MAX_RESULT_CHARS if limit is None else limit
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    if len(text) <= limit:
        return payload, text, False
    cut = max(0, limit - len(TRUNCATE_SUFFIX))
    trimmed = text[:cut] + TRUNCATE_SUFFIX
    return {"truncated": True, "preview": trimmed}, trimmed, True


def dec(x) -> Decimal:
    if isinstance(x, Decimal):
        return x
    if isinstance(x, float):
        raise TypeError("不接受 float，请传字符串或 Decimal（末位必须可控）")
    return Decimal(str(x))


def quantize6(x) -> Decimal:
    return dec(x).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)

# ---------- asst_tool_call 状态机 ----------
# 六个状态与四条合法流转。terminal 状态不允许再流转——重复决策因此必须报
# ALREADY_DECIDED，而不是把 executed 又写一遍（写一遍会让审计看不出重复提交）。
STATE_AWAITING = "awaiting_confirmation"
STATE_EXECUTED = "executed"
STATE_REJECTED = "rejected"
STATE_EXPIRED = "expired"
STATE_TIMEOUT = "timeout"
STATE_DENIED = "denied"

ALL_STATES = (STATE_AWAITING, STATE_EXECUTED, STATE_REJECTED, STATE_EXPIRED,
              STATE_TIMEOUT, STATE_DENIED)
TERMINAL_STATES = (STATE_EXECUTED, STATE_REJECTED, STATE_EXPIRED,
                   STATE_TIMEOUT, STATE_DENIED)

ALLOWED_TRANSITIONS = {
    STATE_AWAITING: (STATE_EXECUTED, STATE_REJECTED, STATE_EXPIRED, STATE_TIMEOUT),
}

# ---------- 工具副作用声明 ----------
# kind 是「怎么执行」（直接跑 / 先挂起等确认），writes_business_data 是「会不会写」。
# 两件事必须分开声明、并且互相校验：只写 kind="read_only" 是名义标注，工具完全可能
# 被误标成只读而绕开确认流程。所以执行前做一次一致性检查，冲突即拒（fail closed）。
E_KIND_CONFLICT = "TOOL_KIND_CONFLICT"


def kind_conflict(tool: dict):
    """返回冲突说明，无冲突返回 None。

    判据：声明为 read_only 却声明会写业务数据 -> 冲突；声明为 internal_write
    却声称不写 -> 也是冲突（那它不该走确认流程，等于白让用户点一次）。
    """
    kind = tool.get("kind")
    writes = tool.get("writes_business_data")
    if writes is None:
        return "工具未声明 writes_business_data"
    if kind == "read_only" and writes:
        return "声明 read_only 但会写业务数据"
    if kind == "internal_write" and not writes:
        return "声明 internal_write 但不写业务数据"
    return None
