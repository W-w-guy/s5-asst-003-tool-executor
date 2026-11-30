# -*- coding: utf-8 -*-
"""本地起一个内嵌 PostgreSQL 16（可选辅助脚本，不参与交付件逻辑）。

为什么需要它：本单按【统一技术约定】落库在 PostgreSQL 16 上，测试也直接查
pg_attribute 与 CHECK 约束，所以没有 PG 时 verify 会直接退出（rc=3），不会
静默跳过。但「没有 PG」不该等于「跑不起来」——这个脚本用 pgserver 随附的
二进制在本机起一个临时实例并把连接串写进 .pg_uri：

    pip install pgserver            # 可选依赖，不在 requirements.txt 里
    python tools/pg_local.py        # 起实例，打印 export ASST_DATABASE_URL=...
    python tools/pg_local.py --stop # 停实例

产线仍然连客户自己的 PG 16，这个脚本只用于复跑与自测。
"""
from __future__ import annotations

import argparse
import os
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(HERE, ".pgdata")
URI_FILE = os.path.join(HERE, ".pg_uri")


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--stop", action="store_true")
    ap.add_argument("--wait", type=int, default=60)
    a = ap.parse_args(argv[1:])

    try:
        import pgserver
    except ImportError:
        print("未安装 pgserver。可选安装：pip install pgserver")
        print("或直接指向已有实例：export ASST_DATABASE_URL=postgresql+psycopg2://u:p@h:5432/db")
        return 3

    if a.stop:
        if os.path.exists(URI_FILE):
            os.remove(URI_FILE)
        print("已请求停止（pgserver 在进程退出时停服；杀后台进程即可）")
        return 0

    srv = pgserver.get_server(DATA, cleanup_mode="stop")
    uri = srv.get_uri()
    # SQLAlchemy 需要 driver 前缀；pgserver 给的是裸 postgresql://
    url = uri.replace("postgresql://", "postgresql+psycopg2://", 1)
    open(URI_FILE, "w", encoding="utf-8").write(url)
    print("已启动：", url)
    print("用法：export ASST_DATABASE_URL='%s'" % url)
    print("然后：python -m alembic upgrade head && python verify.py --strict")
    # 保持句柄存活：pgserver 返回的对象一旦被回收，实例就停止监听。
    # 这里按 --wait 秒轮询等待，便于在另一个终端里跑测试。
    deadline = time.time() + max(60, a.wait)
    while time.time() < deadline:
        time.sleep(10)
    print("等待结束，实例随之停止。如需长驻请用后台进程方式启动。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
