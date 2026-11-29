# -*- coding: utf-8 -*-
"""一键复跑：把四条 AC、契约、变异、PII、打包闸门与幂等一次跑完。

判据写法上的两条硬约束（都踩过）：
  · 数测试条数不能用 `-q` + 正则取 `N passed`：包内 pytest.ini 若已含 addopts=-q，
    再传 -q 就是双重静默，没有汇总行，正则拿到 0。这里显式 -v 且清空 addopts。
  · 分项之和必须等于全量：漏跑文件时这条会立刻红，而不是「看起来都过了」。

--strict：任何 SKIP 都判 FAIL（交付方自验用）；买家复跑可省略。
"""
from __future__ import annotations

import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable

PASS = FAIL = SKIP = 0
LINES = []


def rec(ok, name, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        tag = "[PASS]"
    else:
        FAIL += 1
        tag = "[FAIL]"
    line = "%s %s  %s" % (tag, name, detail)
    print(line)
    LINES.append(line)


def skip(name, why=""):
    global SKIP
    SKIP += 1
    line = "[SKIP] %s  %s" % (name, why)
    print(line)
    LINES.append(line)


def run(args, timeout=900):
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
    ("AC5 契约/边界/错误码", ["tests/test_contract.py"]),
]


def main(argv):
    strict = "--strict" in argv

    counts = []
    for name, files in PARTS:
        rc, n, out = pytest_files(files)
        counts.append(n)
        rec(rc == 0 and n > 0, name, "%d passed" % n)

    rc, n_all, out_all = pytest_files(["tests"])
    rec(rc == 0 and n_all > 0, "AC6 全量测试", "%d passed" % n_all)
    total = sum(counts)
    rec(total == n_all, "AC6.1 分项之和 == 全量",
        "%s = %d / 全量 %d" % (" + ".join(str(c) for c in counts), total, n_all))

    rc, out = run([PY, "tools/mutate.py"])
    m = re.search(r"CAUGHT (\d+) / MISSED (\d+) / INVALID (\d+)", out)
    if m:
        c, ms, inv = (int(x) for x in m.groups())
        rec(rc == 0 and ms == 0 and inv == 0, "AC7 变异自测",
            "CAUGHT %d / MISSED %d / INVALID %d" % (c, ms, inv))
    else:
        rec(False, "AC7 变异自测", "输出无法解析")

    rc, out = run([PY, "tools/pii_scan.py"])
    mm = re.search(r"RESULT scanned=(\d+) hits=(\d+)", out)
    rec(rc == 0 and mm and mm.group(2) == "0", "AC8 包内无真实个人信息/客户名称",
        ("scanned=%s hits=%s" % mm.groups()) if mm else "无 RESULT 行")

    rc, out = run([PY, "tools/selftest_gate.py"])
    rec(rc == 0, "AC9 打包闸门与扫描器自测",
        (out.strip().splitlines() or [""])[-1][:70])

    rc1, o1 = run([PY, "tools/make_zip.py"])
    h1 = re.search(r"zip sha256 = ([0-9a-f]{64})", o1)
    rc2, o2 = run([PY, "tools/make_zip.py"])
    h2 = re.search(r"zip sha256 = ([0-9a-f]{64})", o2)
    rec(bool(h1 and h2 and h1.group(1) == h2.group(1)),
        "AC10 打包幂等（同平台连打两次同 sha256）",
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
