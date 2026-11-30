# -*- coding: utf-8 -*-
"""asst_tool_call：助手工具调用账本（【本单范围】⑥「所有调用写入 asst_tool_call」）。

公共列按【统一技术约定】：id(UUID)、org_id、site_id、created_at、created_by、
updated_at、deleted_at（软删除）。

state 用 CHECK 约束收口到六个状态，六个状态与 engine.ALL_STATES 一致：
  awaiting_confirmation -> executed | rejected | expired | timeout
  另有入口即终态：executed（只读成功）、timeout（只读超时）、denied（被拒）
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

STATES = ("awaiting_confirmation", "executed", "rejected", "expired",
          "timeout", "denied")


def upgrade() -> None:
    op.create_table(
        "asst_tool_call",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True,
                  nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("site_id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tool_call_id", sa.String(length=32), nullable=False),
        sa.Column("conversation_id", sa.String(length=32), nullable=False),
        sa.Column("tool_name", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("args", postgresql.JSONB(), nullable=False),
        sa.Column("state", sa.String(length=24), nullable=False),
        sa.Column("error_code", sa.String(length=40), nullable=True),
        sa.Column("actor_user_id", sa.String(length=64), nullable=False),
        sa.Column("actor_session_id", sa.String(length=64), nullable=False),
        sa.Column("identity", sa.String(length=80), nullable=False),
        sa.Column("result", postgresql.JSONB(), nullable=True),
        sa.Column("elapsed_ms", sa.Integer(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("tool_call_id", name="uq_asst_tool_call_tool_call_id"),
        sa.CheckConstraint(
            "state IN (" + ", ".join("'%s'" % s for s in STATES) + ")",
            name="ck_asst_tool_call_state"),
    )
    op.create_index("ix_asst_tool_call_org_state", "asst_tool_call",
                    ["org_id", "state"])
    op.create_index("ix_asst_tool_call_created_at", "asst_tool_call",
                    ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_asst_tool_call_created_at", table_name="asst_tool_call")
    op.drop_index("ix_asst_tool_call_org_state", table_name="asst_tool_call")
    op.drop_table("asst_tool_call")
