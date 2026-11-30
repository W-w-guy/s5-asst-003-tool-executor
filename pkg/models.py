# -*- coding: utf-8 -*-
"""ORM 模型（SQLAlchemy 2 声明式）。

asst_tool_call 是【本单范围】⑥ 点名的落库目标：「所有调用写入 asst_tool_call」。
公共列按【统一技术约定】给齐：id(UUID)、org_id、site_id、created_at、created_by、
updated_at、deleted_at（软删除）。
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (CheckConstraint, DateTime, Index, Integer, String, Text,
                        func)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

import engine as E   # 状态口径只写在 engine.py 一处，模型与存储都从这里取

STATE_AWAITING = E.STATE_AWAITING
STATE_EXECUTED = E.STATE_EXECUTED
STATE_REJECTED = E.STATE_REJECTED
STATE_EXPIRED = E.STATE_EXPIRED
STATE_TIMEOUT = E.STATE_TIMEOUT
STATE_DENIED = E.STATE_DENIED
ALL_STATES = E.ALL_STATES


class Base(DeclarativeBase):
    pass


class AsstToolCall(Base):
    __tablename__ = "asst_tool_call"

    # ---------- 公共列（统一技术约定） ----------
    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True,
                                          default=uuid.uuid4)
    org_id: Mapped[str] = mapped_column(String(64), nullable=False)
    site_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now())
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now())
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True),
                                                        nullable=True)

    # ---------- 业务列 ----------
    tool_call_id: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    conversation_id: Mapped[str] = mapped_column(String(32), nullable=False)
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    args: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    state: Mapped[str] = mapped_column(String(24), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    actor_user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_session_id: Mapped[str] = mapped_column(String(64), nullable=False)
    identity: Mapped[str] = mapped_column(String(80), nullable=False)
    result: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    elapsed_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True),
                                                        nullable=True)

    __table_args__ = (
        CheckConstraint("state IN (" + ", ".join("'%s'" % s for s in ALL_STATES) + ")",
                        name="ck_asst_tool_call_state"),
        Index("ix_asst_tool_call_org_state", "org_id", "state"),
    )

    def as_dict(self) -> dict:
        return {c.name: getattr(self, c.name) for c in self.__table__.columns}
