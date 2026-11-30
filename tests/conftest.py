# -*- coding: utf-8 -*-
import os
import sys

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.join(HERE, "pkg")
if PKG not in sys.path:
    sys.path.insert(0, PKG)

import executor as EX          # noqa: E402
import downstream_stub as DS   # noqa: E402
import gateway_stub as GW      # noqa: E402
import iam_stub as IAM         # noqa: E402
import engine as E             # noqa: E402


@pytest.fixture(autouse=True)
def clean_state():
    """每个用例前把四个桩的计数与挂起记录清干净。

    必须删空表再重建状态，不能「把上一条改成某个值」——那样会把被测口径一起改掉。
    """
    EX.reset()
    DS.SIM_LATENCY_MS = 0
    yield
    EX.reset()
    DS.SIM_LATENCY_MS = 0


@pytest.fixture
def sales():
    return EX.User("U-1001", "sales", "S-1", "业务员甲")


@pytest.fixture
def intern():
    return EX.User("U-9009", "intern", "S-9", "实习生")


@pytest.fixture
def kb_editor():
    return EX.User("U-2002", "kb_editor", "S-2", "知识库编辑")


@pytest.fixture
def conv():
    return EX.Conversation("C-UT")

# ---------------------------------------------------------------- 数据库
# 建表权归迁移（migrations/）。测试不调 create_all：那样测的是 ORM 声明，
# 而不是买家按 alembic upgrade head 真正建出来的表，schema 漂移会被放过。
import subprocess                                  # noqa: E402

from sqlalchemy import text as _sql_text           # noqa: E402

import db as DB                                    # noqa: E402


def _ensure_schema():
    try:
        insp = DB.get_engine()
        with insp.connect() as conn:
            conn.execute(_sql_text("SELECT 1"))
    except Exception as exc:                       # noqa: BLE001
        pytest.exit(
            "需要 PostgreSQL 16（本包实测 16.2）：连接失败 %s\n"
            "  设 ASST_DATABASE_URL=postgresql+psycopg2://user:pw@host:port/db\n"
            "  再跑 alembic upgrade head（或 python tools/pg_local.py 起一个本地实例）"
            % exc, returncode=3)
    from sqlalchemy import inspect as _inspect
    if "asst_tool_call" in _inspect(DB.get_engine()).get_table_names():
        return
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"],
                       cwd=root, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    assert p.returncode == 0, "alembic upgrade 失败：\n%s\n%s" % (p.stdout, p.stderr)


@pytest.fixture(scope="session", autouse=True)
def schema_ready():
    _ensure_schema()
    yield


@pytest.fixture
def backdate():
    """把某条调用的 created_at 挪到 N 秒前（模拟「10 分钟没人处理」）。

    只动数据，不动 CONFIRM_TTL_SECONDS —— 改常量等于把被测口径一起改了。
    """
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import text as _t

    def _backdate(call_id: str, seconds: int):
        when = datetime.now(timezone.utc) - timedelta(seconds=seconds)
        with DB.get_engine().begin() as conn:
            conn.execute(_t("UPDATE asst_tool_call SET created_at = :t "
                            "WHERE tool_call_id = :k"), {"t": when, "k": call_id})

    return _backdate
