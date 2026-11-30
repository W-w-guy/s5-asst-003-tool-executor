# -*- coding: utf-8 -*-
"""变异测试：把每条规则改坏，确认业务测试真的会红。

三类结果必须分开报，混在一起就是假象：
  CAUGHT  改坏后有测试失败（这条规则真的被验证过）
  MISSED  改坏后依然全绿（要么断言太弱，要么这条分支根本没数据能走到）
  INVALID 锚点没命中（变异本身失效——最危险的一种，看着「没漏抓」其实什么都没测）

实现上的两个硬要求：
  1) 只在系统临时目录的副本里改，交付树全程只读，跑完比对 sha256；
  2) 每处变异跑完立刻用原件覆盖回去，并断言还原后的 sha256 与原件相同 ——
     不复用「下一轮开始时再还原」，那种写法一旦中途崩掉就会把坏字节留在副本里。
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable

ENGINE = "pkg/engine.py"
EXEC = "pkg/executor.py"
IAM = "pkg/iam_stub.py"
STORE = "pkg/store.py"
API = "pkg/api.py"

BUSINESS_TESTS = (
    "tests/test_ac1_read_permission.py",
    "tests/test_ac2_write_confirm.py",
    "tests/test_ac3_call_budget.py",
    "tests/test_ac4_pii.py",
    "tests/test_contract.py",
    "tests/test_rw1_http_confirm.py",
    "tests/test_rw2_asst_tool_call.py",
    "tests/test_rw3_tool_executor_class.py",
)
COPY_DIRS = ("pkg", "tests", "data", "migrations")
COPY_FILES = ("pytest.ini", "alembic.ini", "requirements.txt")

# (名称, 相对路径, 原文, 改成)
# 原文必须是文件里的完整一行（或完整连续行块）——只抄半行时行块比对永远找不到，
# 会报 INVALID，看起来像「没漏抓」，实际是变异从未生效。
MUTATIONS = [
    ("M1 每轮预算 5->99", ENGINE,
     "MAX_TOOL_CALLS_PER_TURN = 5          # 每轮对话最多 5 次工具调用",
     "MAX_TOOL_CALLS_PER_TURN = 99         # 每轮对话最多 5 次工具调用"),
    ("M2 参数纠正 1->99", ENGINE,
     "MAX_ARG_CORRECTIONS = 1              # 参数校验失败最多回给模型纠正 1 次",
     "MAX_ARG_CORRECTIONS = 99             # 参数校验失败最多回给模型纠正 1 次"),
    ("M3 确认有效期 600->99999", ENGINE,
     "CONFIRM_TTL_SECONDS = 600            # 10 分钟未处理即过期",
     "CONFIRM_TTL_SECONDS = 99999          # 10 分钟未处理即过期"),
    ("M4 结果上限 2000->100000", ENGINE,
     "MAX_RESULT_CHARS = 2000              # 结果按 max_result_chars 截断",
     "MAX_RESULT_CHARS = 100000            # 结果按 max_result_chars 截断"),
    ("M5 关掉脱敏开关", ENGINE,
     "MASK_PII = True                      # 回传模型前替换 PII",
     "MASK_PII = False                     # 回传模型前替换 PII"),
    ("M6 身份回落服务账号", ENGINE,
     "ALLOW_SERVICE_ACCOUNT_FALLBACK = False",
     "ALLOW_SERVICE_ACCOUNT_FALLBACK = True"),
    ("M7 手机号占位符置空", ENGINE,
     'PLACEHOLDER_PHONE = "[PHONE]"', 'PLACEHOLDER_PHONE = ""'),
    ("M8 不处理 x-pii 字段", ENGINE,
     "        if isinstance(spec, dict) and spec.get(PII_FIELD_MARK) and key in out:",
     "        if False:"),
    ("M9 永不截断", ENGINE,
     "    if len(text) <= limit:", "    if True:"),
    ("M10 关掉预算判断", EXEC,
     "    if conversation.tool_calls >= E.MAX_TOOL_CALLS_PER_TURN:",
     "    if False:"),
    ("M11 跳过 IAM 校验", EXEC,
     '        ok, why = IAM.check(user, tool.get("required_permissions", ()),\n'
     '                            tool.get("data_scope"))',
     '    ok, why = (True, "skipped")'),
    ("M12 写操作立即执行", EXEC,
     '    if kind == "internal_write":', "    if False:"),
    ("M13 不验会话本人", EXEC,
     '    if rec["user_id"] != user.user_id or rec["session_id"] != user.session_id:',
     "    if False:"),
    ("M14 不验过期", EXEC,
     '    if now - rec["created_at"] > E.CONFIRM_TTL_SECONDS:',
     "    if False:"),
    ("M15 回传前不脱敏", EXEC,
     "    masked = E.mask_value(marked)", "    masked = marked"),
    ("M16 忽略已关停", EXEC,
     '    if tool.get("killed"):', "    if False:"),
    ("M17 忽略角色可见性", EXEC,
     '    if user.role not in tool.get("visible_roles", ()):', "    if False:"),
    ("M18 纠正一次就放弃", EXEC,
     "        if conversation.arg_corrections > E.MAX_ARG_CORRECTIONS:",
     "        if True:"),
    ("M19 不验已处理状态", EXEC,
     '    if rec["state"] != "awaiting_confirmation":', "    if False:"),
    ("M20 服务账号守卫失效", IAM,
     '    if role in ("service", "svc_account", "system"):', "    if False:"),
    # ---------- 返工补齐 1/2/3：接口层与落库层 ----------
    ("M21 状态机放开终态", ENGINE,
     "    STATE_AWAITING: (STATE_EXECUTED, STATE_REJECTED, STATE_EXPIRED, STATE_TIMEOUT),",
     "    STATE_AWAITING: (STATE_EXECUTED, STATE_REJECTED, STATE_EXPIRED, STATE_TIMEOUT),\n"
     "    STATE_EXECUTED: (STATE_REJECTED,),"),
    # 原 M22「允许自 awaiting 复活」是无效变异：生产代码从不做 awaiting->awaiting，
    # 改完没有任何数据能走到，测试自然全绿（MISSED 不代表断言弱，代表变异没改变行为）。
    # 换成「确认后超时不再允许落成 timeout」——这条有真实路径（M36 的对偶）。
    ("M22 awaiting 不允许转 timeout", ENGINE,
     "    STATE_AWAITING: (STATE_EXECUTED, STATE_REJECTED, STATE_EXPIRED, STATE_TIMEOUT),",
     "    STATE_AWAITING: (STATE_EXECUTED, STATE_REJECTED, STATE_EXPIRED),"),
    ("M23 越权改判 400", API,
     "    E.E_CONFIRM_NOT_OWNER: 403,", "    E.E_CONFIRM_NOT_OWNER: 400,"),
    ("M24 过期改判 400", API,
     "    E.E_CONFIRM_EXPIRED: 410,", "    E.E_CONFIRM_EXPIRED: 400,"),
    ("M25 重复决策改判 400", API,
     "    E.E_ALREADY_DECIDED: 409,", "    E.E_ALREADY_DECIDED: 400,"),
    ("M26 不校验 token", API,
     "    info = IAM.resolve_token(token) if token else None",
     "    info = IAM.resolve_token(token) if token else IAM.TOKENS['tok-sales-0001']"),
    ("M27 落库跳过被拒调用", EXEC,
     '        self._persist(rec, conversation, user, E.STATE_DENIED, kind="denied",\n'
     "                      error_code=code)",
     "        pass"),
    ("M28 只读成功不落库", EXEC,
     "                      E.STATE_EXECUTED, result=out[\"result\"],\n"
     "                      elapsed_ms=elapsed_ms)",
     "                      E.STATE_DENIED, result=out[\"result\"],\n"
     "                      elapsed_ms=elapsed_ms)"),
    ("M29 确认后落成 denied", EXEC,
     '        self._transition(tool_call_id, E.STATE_EXECUTED, result=out["result"],',
     '        self._transition(tool_call_id, E.STATE_REJECTED, result=out["result"],'),
    ("M30 软删除不过滤", STORE,
     "        if row is not None and row.deleted_at is not None:\n            return None",
     "        if False:\n            return None"),
    ("M31 存储层不拦非法流转", STORE,
     "            if to_state not in allowed:", "            if False:"),
    ("M32 过期不落库", EXEC,
     "            self._transition(tool_call_id, E.STATE_EXPIRED)",
     "            pass"),
    ("M33 拒绝不落库", EXEC,
     "            self._transition(tool_call_id, E.STATE_REJECTED)",
     "            pass"),
    ("M34 判定读镜像不读库", EXEC,
     "        row = self.store.get(tool_call_id)\n"
     "        if row is None:\n            return None",
     "        row = self.store.get(tool_call_id)\n"
     "        if PENDING.get(tool_call_id) is not None:\n"
     "            return dict(PENDING[tool_call_id])\n"
     "        if row is None:\n            return None"),
    ("M35 公共列缺 created_by", EXEC,
     '            "created_by": user.user_id,', '            "created_by": "",'),
    ("M36 写操作不套超时", EXEC,
     "            raw = fut.result(timeout=timeout_ms / 1000.0)\n"
     "        except FutureTimeout:\n"
     "            fut.cancel()\n"
     "            rec[\"state\"] = E.STATE_TIMEOUT",
     "            raw = fut.result()\n"
     "        except FutureTimeout:\n"
     "            fut.cancel()\n"
     "            rec[\"state\"] = E.STATE_TIMEOUT"),
    ("M37 带分隔符号码不脱敏", ENGINE,
     "_PHONE_SEP = re.compile(r\"(?<!\\d)1[3-9]\\d(?:[-\\s]?\\d{4}){2}(?!\\d)\")",
     "_PHONE_SEP = re.compile(r\"(?<!\\d)1[3-9]\\d{9}(?!\\d)\")"),
    ("M38 关掉副作用声明校验", EXEC,
     "        conflict = E.kind_conflict(tool)",
     "        conflict = None"),
]


def _sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def _fingerprint(root):
    h = {}
    for d in ("pkg", "tests"):
        for dirpath, dirnames, filenames in os.walk(os.path.join(root, d)):
            dirnames[:] = [x for x in dirnames if x != "__pycache__"]
            for f in sorted(filenames):
                if not f.endswith(".py"):
                    continue
                p = os.path.join(dirpath, f)
                h[os.path.relpath(p, root).replace(os.sep, "/")] = _sha(p)
    return h


def _copy_tree(dst):
    for d in COPY_DIRS:
        shutil.copytree(os.path.join(HERE, d), os.path.join(dst, d),
                        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    for f in COPY_FILES:
        src = os.path.join(HERE, f)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(dst, f))


def _run(root):
    return subprocess.run(
        [PY, "-m", "pytest", "-v", "--no-header", "-p", "no:cacheprovider",
         "-o", "addopts="] + list(BUSINESS_TESTS),
        cwd=root, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=900)


def _apply(path, old, new):
    src = open(path, encoding="utf-8").read()
    if old not in src:
        return "anchor_not_found"
    patched = src.replace(old, new, 1)
    if patched == src:
        return "no_change"
    open(path, "w", encoding="utf-8", newline="\n").write(patched)
    return "ok"


def main():
    before = _fingerprint(HERE)
    tmp = tempfile.mkdtemp(prefix="mut1842_")
    base = os.path.join(tmp, "base")
    work = os.path.join(tmp, "work")
    os.makedirs(base)
    os.makedirs(work)
    _copy_tree(base)
    _copy_tree(work)

    proc = _run(work)
    if proc.returncode != 0:
        print("[原件必须全绿] 失败，变异结论无意义")
        print(proc.stdout[-2500:])
        return 4
    print("[原件] 业务测试全绿 PASS（%s）" % os.path.basename(work))

    caught = missed = invalid = 0
    details = []
    for name, rel, old, new in MUTATIONS:
        target = os.path.join(work, rel.replace("/", os.sep))
        pristine = os.path.join(base, rel.replace("/", os.sep))
        st = _apply(target, old, new)
        if st != "ok":
            invalid += 1
            details.append("INVALID %-26s %s (%s)" % (name, rel, st))
            # 即便锚点没命中也要还原，避免把上一处的改动带进下一轮
            shutil.copy2(pristine, target)
            continue
        proc = _run(work)
        red = [l.split("::")[-1].split(" ")[0] for l in proc.stdout.splitlines()
               if l.startswith("FAILED")]
        if proc.returncode == 0:
            missed += 1
            details.append("MISSED  %-26s %s" % (name, rel))
        else:
            caught += 1
            details.append("CAUGHT  %-26s %s  <- %s"
                           % (name, rel, ",".join(red[:3]) or "非测试失败"))
        shutil.copy2(pristine, target)
        if _sha(target) != _sha(pristine):
            print("[还原失败] %s —— 立即中止，不允许带病继续" % rel)
            return 6

    print()
    for line in details:
        print(" ", line)
    print()
    print("MUTATION CAUGHT %d / MISSED %d / INVALID %d（共 %d 处）"
          % (caught, missed, invalid, len(MUTATIONS)))

    after = _fingerprint(HERE)
    changed = [k for k in before if before[k] != after.get(k)]
    if changed:
        print("[交付树未被改动] FAIL: %s" % ", ".join(changed))
        return 5
    print("[交付树未被改动] PASS | %d 个文件 sha256 一致" % len(before))
    return 0 if (missed == 0 and invalid == 0) else 1


if __name__ == "__main__":
    raise SystemExit(main())
