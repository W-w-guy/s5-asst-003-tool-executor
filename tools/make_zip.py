# -*- coding: utf-8 -*-
"""打包：变异残留闸门 -> SHA256SUMS -> zip（幂等）。

两条硬要求：
1) 幂等：同一份源树连打两次，zip 的 sha256 必须相同（固定 date_time 与 external_attr）。
   跨平台字节不可比（不同 zlib 实现），所以只能声明「同平台连打两次一致」。
2) 闸门：源树里出现任何「被改坏的写法」就拒绝打包（rc=2 并报编号）。
   靠「记得还原」不可靠 —— 进程死在「已写入变异体、未还原」之间时，
   坏字节就会留进包里。所以在打包这一步物理拦住。

判据是「old 不在了 且 new 在」，且按行块比较：只做子串比较时，
new 是 old 的前缀会 100% 误报，old 是 new 的前缀会 100% 漏报，两种都踩过。
"""
from __future__ import annotations

import hashlib
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(HERE, "dist")
NAME = "s5_asst_003_tool_executor.zip"

INCLUDE = ["pkg", "tests", "tools", "data", "docs", "migrations",
           "ACCEPTANCE.md", "DATA_PROVENANCE.md", "README.md",
           "pytest.ini", "alembic.ini", "requirements.txt", "verify.py"]

EXCLUDE_DIRS = {"__pycache__", ".pytest_cache", ".hypothesis", ".git",
                "dist", ".mypy_cache", ".ruff_cache"}
EXCLUDE_FILES = {".verify.lock", "SHA256SUMS", ".DS_Store", ".mutate_counter"}
EXCLUDE_PREFIX = ("_",)
KEEP_ALWAYS = {"__init__.py"}          # 下划线开头但必需（这个坑踩过两次）

FIXED_MTIME = (2026, 1, 1, 0, 0, 0)

# 进包但不进 SHA256SUMS 的前缀：跑一遍测试后字节会变的都不进。
SUMS_SKIP_PREFIX = ("docs/verify", "docs/mutate")


def _variants():
    sys.path.insert(0, HERE)
    from tools.mutate import MUTATIONS
    return list(MUTATIONS)


def _block_in(text, pattern):
    plines = [l.strip() for l in pattern.splitlines() if l.strip()]
    if not plines:
        return False
    tl = [l.strip() for l in text.splitlines()]
    n = len(plines)
    for i in range(len(tl) - n + 1):
        if tl[i:i + n] == plines:
            return True
    return False


def check_no_mutation_residue(root=None):
    """返回 (ok, 残留列表, 锚点失效列表)。三种情况分开报，不能混。"""
    root = root or HERE
    residue, stale = [], []
    for name, rel, old, new in _variants():
        p = os.path.join(root, rel.replace("/", os.sep))
        if not os.path.isfile(p):
            stale.append((name, rel, "文件不存在"))
            continue
        src = open(p, encoding="utf-8").read()
        # 顺序不能反：new 常常「包含」old（例如在两行之间插一行，old 仍是 new 的第一行）。
        # 先判 old 就会把「已注入」看成「原件还好」，M21 就是这样漏报的。
        if _block_in(src, new):
            residue.append((name, rel))
        elif not _block_in(src, old):
            stale.append((name, rel, "old 与 new 都不在"))
    return (not residue), residue, stale


def _walk_files():
    files = []
    for item in INCLUDE:
        p = os.path.join(HERE, item)
        if os.path.isfile(p):
            files.append(item)
            continue
        if not os.path.isdir(p):
            continue
        for dirpath, dirnames, filenames in os.walk(p):
            dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS)
            for f in sorted(filenames):
                if f in EXCLUDE_FILES:
                    continue
                if f.startswith(EXCLUDE_PREFIX) and f not in KEEP_ALWAYS:
                    continue
                full = os.path.join(dirpath, f)
                files.append(os.path.relpath(full, HERE).replace(os.sep, "/"))
    return sorted(set(files))


def write_sums(files):
    lines = []
    for rel in files:
        if rel.startswith(SUMS_SKIP_PREFIX):
            continue
        h = hashlib.sha256(open(os.path.join(HERE, rel.replace("/", os.sep)), "rb").read()).hexdigest()
        lines.append("%s  %s" % (h, rel))
    with open(os.path.join(HERE, "SHA256SUMS"), "w", encoding="utf-8",
              newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    return len(lines)


def make_zip(files):
    os.makedirs(DIST, exist_ok=True)
    out = os.path.join(DIST, NAME)
    if os.path.exists(out):
        os.remove(out)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in files + ["SHA256SUMS"]:
            p = os.path.join(HERE, rel.replace("/", os.sep))
            zi = zipfile.ZipInfo(rel, date_time=FIXED_MTIME)
            zi.external_attr = (0o644 & 0xFFFF) << 16
            zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, open(p, "rb").read())
    return out


def main():
    ok, residue, stale = check_no_mutation_residue()
    if not ok:
        print("拒绝打包：源树里残留了变异体，打出去就是坏交付件")
        for name, rel in residue:
            print("  - %s  (%s)" % (name, rel))
        return 2
    if stale:
        print("拒绝打包：有变异锚点在源树里找不到，闸门已经失效")
        for name, rel, why in stale:
            print("  - %s  (%s): %s" % (name, rel, why))
        return 2
    print("[闸门] 源树无变异残留  PASS（检查 %d 条变异体，锚点全部命中）" % len(_variants()))

    files = _walk_files()
    n = write_sums(files)
    print("[校验和] SHA256SUMS 写出 %d 条（跳过运行产物 %d 个）"
          % (n, sum(1 for f in files if f.startswith(SUMS_SKIP_PREFIX))))
    out = make_zip(files)
    size = os.path.getsize(out)
    sha = hashlib.sha256(open(out, "rb").read()).hexdigest()
    print("[打包] %s  %d 字节（%d 个文件）" % (NAME, size, len(files) + 1))
    print("[打包] zip sha256 = %s" % sha)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
