# -*- coding: utf-8 -*-
"""asst_tool_call 的唯一写入口。

为什么所有状态变更都收在 transition() 一处：
  · 审计需要「谁在什么时候把哪条调用改成了什么」，散在各处写 UPDATE 就对不上了；
  · 状态机是产品口径（engine.ALLOWED_TRANSITIONS），存储层必须真的按它拦，
    否则 executed 被改写一遍，`重复决策` 这类缺陷在库里看不出来。

软删除：get() 默认过滤 deleted_at IS NOT NULL 的行——「读不到」与「没这条」在
调用方看来必须一致，否则已删记录还能被确认执行。
"""
from __future__ import annotations

import os
import sys
import uuid
from datetime import datetime, timezone

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from sqlalchemy import delete, func, select          # noqa: E402

import db                                             # noqa: E402
import engine as E                                    # noqa: E402
from models import AsstToolCall                        # noqa: E402


class IllegalTransition(RuntimeError):
    """把调用从终态再改一次（或从不可确认状态流转）。"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_uuid(key: str):
    try:
        return uuid.UUID(str(key))
    except (ValueError, AttributeError, TypeError):
        return None


class SqlStore:
    def __init__(self, session_factory=None):
        self._factory = session_factory

    # ------------------------------------------------------------ 内部
    def _session(self):
        if self._factory is None:
            self._factory = db.get_session_factory()
        return self._factory()

    def _load(self, sess, key: str):
        """按 tool_call_id 取；不是 UUID 就算了，是 UUID 再按主键取一次。

        路径参数在订单里叫 {id}，业务代码里叫 tool_call_id，两种写法都要能取到。
        """
        row = sess.execute(
            select(AsstToolCall).where(AsstToolCall.tool_call_id == str(key))
        ).scalar_one_or_none()
        if row is None:
            uid = _as_uuid(key)
            if uid is not None:
                row = sess.execute(
                    select(AsstToolCall).where(AsstToolCall.id == uid)
                ).scalar_one_or_none()
        if row is not None and row.deleted_at is not None:
            return None
        return row

    # ------------------------------------------------------------ 写
    def insert(self, rec: dict) -> dict:
        row = AsstToolCall(
            id=uuid.uuid4(),
            org_id=rec["org_id"],
            site_id=rec["site_id"],
            created_at=rec.get("created_at") or _now(),
            created_by=rec["created_by"],
            updated_at=_now(),
            deleted_at=None,
            tool_call_id=rec["tool_call_id"],
            conversation_id=rec["conversation_id"],
            tool_name=rec["tool_name"],
            kind=rec.get("kind") or "read_only",
            args=rec.get("args") or {},
            state=rec["state"],
            error_code=rec.get("error_code"),
            actor_user_id=rec["actor_user_id"],
            actor_session_id=rec["actor_session_id"],
            identity=rec.get("identity") or "",
            result=rec.get("result"),
            elapsed_ms=rec.get("elapsed_ms"),
            decided_at=_now() if rec["state"] in E.TERMINAL_STATES else None,
        )
        with self._session() as sess:
            sess.add(row)
            sess.commit()
        return row.as_dict()

    def transition(self, key: str, to_state: str, **fields) -> dict:
        with self._session() as sess:
            row = self._load(sess, key)
            if row is None:
                raise LookupError("调用记录不存在：%s" % key)
            allowed = E.ALLOWED_TRANSITIONS.get(row.state, ())
            if to_state not in allowed:
                raise IllegalTransition(
                    "%s -> %s 不是合法流转（当前 %s）" % (row.state, to_state, row.state))
            row.state = to_state
            row.updated_at = _now()
            if to_state in E.TERMINAL_STATES:
                row.decided_at = _now()
            for k, v in fields.items():
                if not hasattr(row, k):
                    raise AttributeError("asst_tool_call 没有列 %s" % k)
                setattr(row, k, v)
            sess.commit()
            return row.as_dict()

    def soft_delete(self, key: str) -> int:
        with self._session() as sess:
            row = self._load(sess, key)
            if row is None:
                return 0
            row.deleted_at = _now()
            row.updated_at = _now()
            sess.commit()
            return 1

    # ------------------------------------------------------------ 读
    def get(self, key: str) -> dict | None:
        with self._session() as sess:
            row = self._load(sess, key)
            return None if row is None else row.as_dict()

    def state_counts(self) -> dict:
        with self._session() as sess:
            rows = sess.execute(
                select(AsstToolCall.state, func.count())
                .where(AsstToolCall.deleted_at.is_(None))
                .group_by(AsstToolCall.state)
            ).all()
        return {k: v for k, v in rows}

    def all_rows(self) -> list[dict]:
        with self._session() as sess:
            rows = sess.execute(
                select(AsstToolCall).order_by(AsstToolCall.created_at,
                                              AsstToolCall.tool_call_id)
            ).scalars().all()
        return [r.as_dict() for r in rows]

    # ------------------------------------------------------------ 测试
    def reset_table(self) -> None:
        with self._session() as sess:
            sess.execute(delete(AsstToolCall))
            sess.commit()


_DEFAULT: SqlStore | None = None


def default_store() -> SqlStore:
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = SqlStore()
    return _DEFAULT


def set_default_store(store) -> None:
    global _DEFAULT
    _DEFAULT = store
