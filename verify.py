# -*- coding: utf-8 -*-
"""一键复跑：把各条 AC、接口层、落库层、迁移、变异、PII、打包闸门与幂等一次跑完。

判据写法上的三条硬约束（都踩过）：
  · 数测试条数不能用 `-q` + 正则取 `N passed`：包内 pytest.ini 若已含 addopts=-q，
    再传 -q 就是双重静默，没有汇总行，正则拿到 0。这里显式 -v 且清空 addopts。
  · 分项之和必须等于全量：漏跑文件时这条会立刻红，而不是「看起来都过了」。
  · 数据库类断言必须回库读，不能只信函数返回值。

--strict：任何 SKIP 都判 FAIL（交付方自验用）；买家复跑可省略。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
sys.path.insert(0, os.path.join(HERE, "pkg"))

PASS = FAIL = SKIP = 0


def rec(ok, name, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        tag = "[PASS]"
    else:
        FAIL += 1
        tag = "[FAIL]"
    print("%s %s  %s" % (tag, name, detail))


def skip(name, why=""):
    global SKIP
    SKIP += 1
    print("[SKIP] %s  %s" % (name, why))


def run(args, timeout=1200):
    p = subprocess.run(args, cwd=HERE, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def count_passed(out):
    return len(re.findall(r"\bPASSED\b", out))


def pytest_files(files):
    args = [PY, "-m", "pytest", "-v", "--no-header", "-p", "no:cacheprovider",
            "-o", "addopts="] + list(files)
    rc, out = run(args)
    return rc, count_passed(out), out


PARTS = [
    ("AC1 无权限调只读工具：报错且下游 0 次", ["tests/test_ac1_read_permission.py"]),
    ("AC2 internal_write 确认前后行为与复核入队", ["tests/test_ac2_write_confirm.py"]),
    ("AC3 第 6 次工具调用被拒 + 参数纠正/超时", ["tests/test_ac3_call_budget.py"]),
    ("AC4 回传模型的内容只有占位符", ["tests/test_ac4_pii.py"]),
    ("契约/边界/错误码", ["tests/test_contract.py"]),
    ("返工① 两个 HTTP 确认接口（含越权/过期/重复/404/401）",
     ["tests/test_rw1_http_confirm.py"]),
    ("返工② 所有调用写入 asst_tool_call（六态与公共列）",
     ["tests/test_rw2_asst_tool_call.py"]),
    ("返工③ ToolExecutor.execute 类入口", ["tests/test_rw3_tool_executor_class.py"]),
]


def db_checks():
    import db as DB
    from sqlalchemy import text

    try:
        ver = DB.server_version()
    except Exception as exc:                                   # noqa: BLE001
        rec(False, "DB1 连上 PostgreSQL", str(exc)[:120])
        return
    rec(ver.startswith("16"), "DB1 PostgreSQL 16", "SHOW server_version = %s" % ver)

    with DB.get_engine().connect() as conn:
        cols = conn.execute(text(
            "SELECT a.attname FROM pg_attribute a JOIN pg_class c "
            "ON c.oid = a.attrelid WHERE c.relname = 'asst_tool_call' "
            "AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum")).scalars().all()
    need = ["id", "org_id", "site_id", "created_at", "created_by", "updated_at",
            "deleted_at", "tool_call_id", "state"]
    missing = [c for c in need if c not in cols]
    rec(not missing and len(cols) == 20, "DB2 asst_tool_call 列齐（公共列 + 业务列）",
        "共 %d 列，缺 %s" % (len(cols), missing or "无"))

    # 迁移往返：downgrade 到 base 再 upgrade，回读 alembic_version
    from alembic import command
    from alembic.config import Config
    cfg = Config(os.path.join(HERE, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(HERE, "migrations"))
    command.downgrade(cfg, "base")
    with DB.get_engine().connect() as conn:
        left = conn.execute(text("SELECT to_regclass('public.asst_tool_call')")).scalar()
    ok_down = left is None
    command.upgrade(cfg, "head")
    with DB.get_engine().connect() as conn:
        rev = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
        again = conn.execute(text("SELECT to_regclass('public.asst_tool_call')")).scalar()
    rec(ok_down and rev == "0001" and again == "asst_tool_call",
        "DB3 迁移往返（downgrade base -> upgrade head）",
        "downgrade 后表=%s / upgrade 后 version_num=%s" % (left, rev))

    # HTTP 路由存在性：从 OpenAPI 读，不靠 grep 源码
    import api as API
    paths = sorted(API.app.openapi()["paths"].keys())
    want = ["/api/assistant/tool-calls/{call_id}/confirm",
            "/api/assistant/tool-calls/{call_id}/reject"]
    rec(all(w in paths for w in want) and len(paths) == 2,
        "DB4 两个确认接口已在 FastAPI 路由表",
        json.dumps(paths, ensure_ascii=False))


def main(argv):
    strict = "--strict" in argv

    counts = []
    for name, files in PARTS:
        rc, n, out = pytest_files(files)
        counts.append(n)
        rec(rc == 0 and n > 0, name, "%d passed" % n)

    rc, n_all, out_all = pytest_files(["tests"])
    rec(rc == 0 and n_all > 0, "全量测试", "%d passed" % n_all)
    total = sum(counts)
    rec(total == n_all, "分项之和 == 全量",
        "%s = %d / 全量 %d" % (" + ".join(str(c) for c in counts), total, n_all))

    db_checks()

    rc, out = run([PY, "tools/mutate.py"])
    m = re.search(r"CAUGHT (\d+) / MISSED (\d+) / INVALID (\d+)", out)
    if m:
        c, ms, inv = (int(x) for x in m.groups())
        rec(rc == 0 and ms == 0 and inv == 0, "变异自测",
            "CAUGHT %d / MISSED %d / INVALID %d" % (c, ms, inv))
    else:
        rec(False, "变异自测", "输出无法解析")

    rc, out = run([PY, "tools/pii_scan.py"])
    mm = re.search(r"RESULT scanned=(\d+) hits=(\d+)", out)
    rec(rc == 0 and mm and mm.group(2) == "0", "包内无真实个人信息/客户名称",
        ("scanned=%s hits=%s" % mm.groups()) if mm else "无 RESULT 行")

    rc, out = run([PY, "tools/selftest_gate.py"])
    rec(rc == 0, "打包闸门与扫描器自测",
        (out.strip().splitlines() or [""])[-1][:70])

    rc1, o1 = run([PY, "tools/make_zip.py"])
    h1 = re.search(r"zip sha256 = ([0-9a-f]{64})", o1)
    rc2, o2 = run([PY, "tools/make_zip.py"])
    h2 = re.search(r"zip sha256 = ([0-9a-f]{64})", o2)
    rec(bool(h1 and h2 and h1.group(1) == h2.group(1)),
        "打包幂等（同平台连打两次同 sha256）",
        "两次一致" if (h1 and h2) else "未产出")

    print()
    print("SUMMARY %d/%d PASS | SKIP %d（未真跑，不计入通过）"
          % (PASS, PASS + FAIL, SKIP))
    if strict and SKIP:
        print("STRICT: 有 %d 项被跳过，判 FAIL" % SKIP)
        return 1
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
