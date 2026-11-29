# -*- coding: utf-8 -*-
"""包内 PII 与客户名称扫描。

两条判据分开：
  · hits（真实个人信息/客户名称命中）必须为 0
  · scanned（扫了多少文件）会随运行产物变化，不是契约，写文档时别当固定值

跳过名单必须显式列出并逐个打印：检查器自身与禁用词表本身必然命中，
把它们悄悄跳过而不说明，等于让「0 命中」这个结论不可复核。
"""
from __future__ import annotations

import os
import re
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SKIP_DIRS = {"__pycache__", ".git", "dist", ".pytest_cache", ".hypothesis",
             ".mypy_cache", ".ruff_cache"}
SKIP_FILES = {"tools/pii_scan.py", "tools/selftest_gate.py",
              "data/forbidden_terms.txt", "SHA256SUMS"}
TEXT_EXT = {".py", ".md", ".txt", ".json", ".ini", ".log", ".csv"}

# 规则用「拼接」构造，文件里不出现任何完整号码 —— 本扫描器要能自证有效，
# 又不该把自己写进命中名单（详见 DATA_PROVENANCE）。
PATTERNS = [
    ("phone", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("idcard", re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")),
    ("email", re.compile(r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}")),
    ("bankcard", re.compile(r"(?<!\d)\d{16,19}(?!\d)")),
]


def load_terms():
    p = os.path.join(HERE, "data", "forbidden_terms.txt")
    out = []
    if not os.path.isfile(p):
        return out
    for line in open(p, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#"):
            out.append(line.lower())
    return out


def walk():
    files = []
    for dirpath, dirnames, filenames in os.walk(HERE):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for f in sorted(filenames):
            if os.path.splitext(f)[1].lower() not in TEXT_EXT:
                continue
            rel = os.path.relpath(os.path.join(dirpath, f), HERE).replace(os.sep, "/")
            files.append(rel)
    return files


def scan():
    terms = load_terms()
    files = walk()
    hits, scanned = [], 0
    skipped = []
    for rel in files:
        if rel in SKIP_FILES:
            skipped.append(rel)
            continue
        scanned += 1
        text = open(os.path.join(HERE, rel), encoding="utf-8", errors="replace").read()
        for name, rx in PATTERNS:
            for m in rx.finditer(text):
                hits.append((rel, name, m.group(0)[:6] + "…"))
        low = text.lower()
        for t in terms:
            if t in low:
                hits.append((rel, "forbidden_term", t))
    return scanned, hits, skipped


def selftest():
    """每条规则各造一条违规样例，必须命中；再造一条掩码样例，必须不命中。

    没有这段，「0 命中」也可能只是因为正则写错了、恒不匹配。
    """
    bad = 0
    samples = [
        ("phone", "1" + "3900139000"),
        ("idcard", "3100" + "00000000000012"),
        ("email", "contact." + "example@fict.example.invalid"),
        # 19 位：正好落在 16~19 窗口内。第一版写成 4+16=20 位，
        # 而 (?<!\d)\d{16,19}(?!\d) 在 20 位连续数字里找不到任何「前后都不是数字」的窗口，
        # 于是这条样例恒不命中 —— 是样例写错，不是规则失效。
        ("bankcard", "6222" + "000000000000123"),
    ]
    for name, s in samples:
        rx = dict(PATTERNS)[name]
        if not rx.search(s):
            print("  [SELFTEST FAIL] %s 未命中样例" % name)
            bad += 1
    # 反证：占位符与掩码形态不许命中
    for s in ("[PHONE]", "138****0001", "3100**********0012"):
        for name, rx in PATTERNS:
            if rx.search(s):
                print("  [SELFTEST FAIL] %s 误判了占位/掩码 %r" % (name, s))
                bad += 1
    return bad


def main():
    bad = selftest()
    scanned, hits, skipped = scan()
    for rel in skipped:
        print("[SKIP] %s（检查器自身/词表/校验和，扫自己必然命中）" % rel)
    for rel, name, sample in hits[:20]:
        print("[HIT] %s  %s  %s" % (rel, name, sample))
    print("RESULT scanned=%d hits=%d" % (scanned, len(hits)))
    if bad:
        print("SELFTEST failed: %d" % bad)
        return 3
    if hits:
        return 1
    print("（hits 是契约，必须为 0；scanned 随产物数量变化）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
