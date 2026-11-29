# -*- coding: utf-8 -*-
"""打包闸门自测：证明「源树有变异残留时会拒绝打包」。

只断言「干净时能打包」等于没有闸门——那种断言在闸门被改成无条件放行时照样通过。
所以必须逐条注入，并断言①被拒 ②输出里报出正确编号。注入只在临时副本里做。
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import tools.make_zip as MZ          # noqa: E402
from tools.mutate import MUTATIONS   # noqa: E402

PASS = FAIL = 0


def check(cond, name, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("[PASS] %s  %s" % (name, detail))
    else:
        FAIL += 1
        print("[FAIL] %s  %s" % (name, detail))


def _copy(root):
    for d in ("pkg", "tests", "tools", "data"):
        shutil.copytree(os.path.join(HERE, d), os.path.join(root, d),
                        ignore=shutil.ignore_patterns("__pycache__"))


def _inject(root, name, rel, old, new):
    p = os.path.join(root, rel.replace("/", os.sep))
    src = open(p, encoding="utf-8").read()
    if old not in src:
        return False
    open(p, "w", encoding="utf-8", newline="\n").write(src.replace(old, new, 1))
    return open(p, encoding="utf-8").read() != src


def main():
    tmp = tempfile.mkdtemp(prefix="gate1842_")

    # 1) 干净源树：必须放行，且锚点全部命中（锚点失效也要报，不能静默跳过）
    clean = os.path.join(tmp, "clean")
    os.makedirs(clean)
    _copy(clean)
    ok, residue, stale = MZ.check_no_mutation_residue(clean)
    check(ok and not residue and not stale, "干净源树放行且锚点全部命中",
          "%d 条变异体" % len(MUTATIONS))

    # 2) 逐条注入：每一处都必须被拒绝，且报出该编号
    for idx, (name, rel, old, new) in enumerate(MUTATIONS):
        work = os.path.join(tmp, "inj_%02d" % idx)
        os.makedirs(work)
        _copy(work)
        if not _inject(work, name, rel, old, new):
            check(False, "注入生效 %s" % name, "锚点未命中或内容未变")
            continue
        ok2, residue2, _stale2 = MZ.check_no_mutation_residue(work)
        hit = any(n == name for n, _r in residue2)
        check((not ok2) and hit, "注入后必须被拒 %s" % name,
              "residue=%d" % len(residue2))

    # 3) 反证：把清单置空（闸门被改瞎），同样注入过的那份必须「放行」。
    #    这条证明第 1 项「干净时放行」本身不能说明闸门有效，必须有第 2 项。
    name0, rel0, old0, new0 = MUTATIONS[0]
    blind = os.path.join(tmp, "blind")
    os.makedirs(blind)
    _copy(blind)
    _inject(blind, name0, rel0, old0, new0)
    orig = MZ._variants
    MZ._variants = lambda: []
    ok3, _r3, _s3 = MZ.check_no_mutation_residue(blind)
    MZ._variants = orig
    check(ok3, "闸门被改瞎时注入过的树会被放行（说明必须逐条注入才测得准）", "")

    # 4) 排除规则不许误伤 __init__.py
    names = MZ._walk_files()
    check("pkg/__init__.py" in names and "tools/__init__.py" in names,
          "下划线排除规则不误伤 __init__.py",
          "共 %d 个文件" % len(names))

    # 5) PII 扫描器的正向能力：每条规则必须真能命中
    import tools.pii_scan as PS
    bad = PS.selftest()
    check(bad == 0, "PII 扫描器每条规则各有一条样例必须命中", "fails=%d" % bad)

    print()
    print("GATE SELFTEST %s（%d 项失败）" % ("PASS" if FAIL == 0 else "FAIL", FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
