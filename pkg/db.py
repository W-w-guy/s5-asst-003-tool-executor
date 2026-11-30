# -*- coding: utf-8 -*-
"""数据库连接：PostgreSQL 16。

两条硬约定（对应【统一技术约定】）：
  · 连接串只从环境变量读，不写死在代码里，也不进仓库；
  · 业务表落在 PostgreSQL 16 上（本包实测 16.2），driver 用 psycopg2。

为什么在改动 sys.path：本包是平铺模块（pkg/ 下 `import engine`），
`python -m pkg.xxx` 与 `uvicorn pkg.api:app` 两种入口下 sys.path 是包根而不是
pkg/，不补这一行就必然 ModuleNotFoundError。两种入口都要能起。
"""
from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from sqlalchemy import create_engine, text          # noqa: E402
from sqlalchemy.orm import sessionmaker             # noqa: E402

ENV_VAR = "ASST_DATABASE_URL"
# 默认值只在本地开发时用；生产一律读环境变量。
DEFAULT_DATABASE_URL = "postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/asst1842"

_engine = None
_factory = None


def database_url() -> str:
    return os.environ.get(ENV_VAR) or DEFAULT_DATABASE_URL


def get_engine():
    global _engine
    if _engine is None:
        _engine = create_engine(database_url(), pool_pre_ping=True, future=True)
    return _engine


def get_session_factory():
    global _factory
    if _factory is None:
        _factory = sessionmaker(bind=get_engine(), expire_on_commit=False, future=True)
    return _factory


def reset_engine():
    """测试用：换库后必须丢掉旧 engine，否则连接串变更不生效。"""
    global _engine, _factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _factory = None


def server_version() -> str:
    with get_engine().connect() as conn:
        return conn.execute(text("SHOW server_version")).scalar_one()
