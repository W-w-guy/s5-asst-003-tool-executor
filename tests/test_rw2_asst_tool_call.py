# -*- coding: utf-8 -*-
"""补齐项 2／3：所有调用真的写进了 asst_tool_call（【本单范围】⑥）。

判据是「表里有没有那行、状态对不对、公共列齐不齐」，不是「代码里调没调 insert」。
所以每条用例都回库读一次，并且用硬编码的状态计数（不是「每档 >=1」——
那种写法在同一条规则被改坏时仍然成立）。
"""
import uuid

import pytest
from sqlalchemy import text as sqltext

import db as DB
import downstream_stub as DS
import engine as E
import executor as EX
import gateway_stub as GW
import registry as REG

ARGS = {"member_id": "M-0001", "summary": "电话沟通需求，约下周拜访"}

# 20 列，顺序即 attnum 顺序。硬编码：改一列就必须同时改这里，否则报警。
EXPECTED_COLUMNS = [
    "id", "org_id", "site_id", "created_at", "created_by", "updated_at",
    "deleted_at", "tool_call_id", "conversation_id", "tool_name", "kind",
    "args", "state", "error_code", "actor_user_id", "actor_session_id",
    "identity", "result", "elapsed_ms", "decided_at",
]


def _store():
    return EX.default_executor().store


def _row(call_id):
    return _store().get(call_id)


# ---------------------------------------------------------------- 六种结局都留痕
def test_every_outcome_writes_exactly_one_row(sales, intern, backdate):
    """七次调用、六种结局，逐档硬编码计数。

    两个坑都在这里踩过：① 不能写成「每档 >= 1」——某档改坏后其它档仍在，计数照样
    成立；② 每步必须用独立会话——预算 5 次/轮，共用会话时第 6 步会被预算拒掉，
    于是「过期」那一步根本没生成等待确认的记录，看起来像状态机少了 expired。
    """
    c1, c2, c3 = (EX.Conversation("C-1"), EX.Conversation("C-2"),
                  EX.Conversation("C-3"))
    # 1 只读成功 -> executed
    ok = EX.execute("member_profile_get", {"member_id": "M-0001"}, sales, c1)
    assert ok["state"] == "executed"
    # 2 权限不足 -> denied
    denied = EX.execute("member_profile_get", {"member_id": "M-0001"}, intern, c1)
    assert denied["error"] == E.E_PERMISSION_DENIED
    # 3 内部写入挂起 -> awaiting_confirmation（一直挂着不处理）
    pend = EX.execute("lead_followup_create", ARGS, sales, c1)
    assert pend["state"] == "awaiting_confirmation"
    # 4 确认 -> executed
    w1 = EX.execute("lead_followup_create", ARGS, sales, c2)["tool_call_id"]
    assert EX.confirm(w1, sales)["state"] == "executed"
    # 5 拒绝 -> rejected
    w2 = EX.execute("lead_followup_create", ARGS, sales, c2)["tool_call_id"]
    assert EX.reject(w2, sales)["state"] == "rejected"
    # 6 过期 -> expired
    w3 = EX.execute("lead_followup_create", ARGS, sales, c2)["tool_call_id"]
    backdate(w3, 601)
    assert EX.confirm(w3, sales)["error"] == E.E_CONFIRM_EXPIRED
    # 7 只读超时 -> timeout
    old_timeout = REG.REGISTRY["member_profile_get"]["timeout_ms"]
    REG.REGISTRY["member_profile_get"]["timeout_ms"] = 40
    DS.SIM_LATENCY_MS = 250
    try:
        to = EX.execute("member_profile_get", {"member_id": "M-0001"}, sales, c3)
    finally:
        REG.REGISTRY["member_profile_get"]["timeout_ms"] = old_timeout
    assert to["error"] == E.E_TIMEOUT

    counts = _store().state_counts()
    assert counts == {"executed": 2, "denied": 1, "awaiting_confirmation": 1,
                      "rejected": 1, "expired": 1, "timeout": 1}, counts
    assert len(_store().all_rows()) == 7
    DS.SIM_LATENCY_MS = 0


def test_public_columns_are_complete_and_filled(sales, conv):
    r = EX.execute("member_profile_get", {"member_id": "M-0001"}, sales, conv)
    row = _row(r["tool_call_id"])
    assert isinstance(row["id"], uuid.UUID)
    assert row["org_id"] == sales.org_id == "ORG-0001"
    assert row["site_id"] == sales.site_id == "SITE-0001"
    assert row["created_by"] == "U-1001"
    assert row["created_at"] is not None and row["updated_at"] is not None
    assert row["deleted_at"] is None
    assert row["actor_session_id"] == "S-1"
    assert row["identity"] == "user:U-1001"


def test_table_columns_match_expected_exactly():
    with DB.get_engine().connect() as conn:
        rows = conn.execute(sqltext(
            "SELECT a.attname FROM pg_attribute a "
            "JOIN pg_class c ON c.oid = a.attrelid "
            "WHERE c.relname = 'asst_tool_call' AND a.attnum > 0 "
            "AND NOT a.attisdropped ORDER BY a.attnum")).scalars().all()
    assert list(rows) == EXPECTED_COLUMNS


def test_state_column_has_check_constraint():
    """六个状态由数据库收口——写进第七种状态必须被拒。"""
    with DB.get_engine().connect() as conn:
        src = conn.execute(sqltext(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname = 'ck_asst_tool_call_state'")).scalar_one()
    for s in E.ALL_STATES:
        assert "'%s'" % s in src
    with pytest.raises(Exception) as ei:
        with DB.get_engine().begin() as conn:
            conn.execute(sqltext(
                "INSERT INTO asst_tool_call (id, org_id, site_id, created_at, "
                "created_by, updated_at, tool_call_id, conversation_id, tool_name, "
                "kind, args, state, actor_user_id, actor_session_id, identity) "
                "VALUES (gen_random_uuid(), 'O', 'S', now(), 'U', now(), 'TC-x', "
                "'C', 't', 'k', '{}', 'not_a_state', 'U', 'S', 'u')"))
    assert "ck_asst_tool_call_state" in str(ei.value)


# ---------------------------------------------------------------- 状态流转
def test_confirm_updates_updated_at_and_decided_at(sales, conv):
    cid = EX.execute("lead_followup_create", ARGS, sales, conv)["tool_call_id"]
    before = _row(cid)
    assert before["state"] == "awaiting_confirmation"
    assert before["decided_at"] is None
    EX.confirm(cid, sales)
    after = _row(cid)
    assert after["state"] == "executed"
    assert after["decided_at"] is not None
    assert after["updated_at"] > before["updated_at"]
    assert after["created_at"] == before["created_at"]


def test_illegal_transition_is_rejected_by_store(sales, conv):
    cid = EX.execute("lead_followup_create", ARGS, sales, conv)["tool_call_id"]
    EX.confirm(cid, sales)
    import store as STORE
    with pytest.raises(STORE.IllegalTransition):
        _store().transition(cid, E.STATE_REJECTED)


def test_denied_row_carries_error_code_and_no_result(sales, intern, conv):
    r = EX.execute("member_profile_get", {"member_id": "M-0001"}, intern, conv)
    row = _row(r["tool_call_id"])
    assert row["state"] == "denied"
    assert row["error_code"] == E.E_PERMISSION_DENIED
    assert row["result"] is None
    assert row["kind"] == "denied"


def test_confirm_that_times_out_is_recorded_as_timeout_not_executed(sales, conv):
    """「确认后执行超时」必须落成 timeout：写成 executed 会让审计以为写成功了。"""
    cid = EX.execute("lead_followup_create", ARGS, sales, conv)["tool_call_id"]
    old_timeout = REG.REGISTRY["lead_followup_create"]["timeout_ms"]
    REG.REGISTRY["lead_followup_create"]["timeout_ms"] = 40
    DS.SIM_LATENCY_MS = 250
    try:
        out = EX.confirm(cid, sales)
    finally:
        REG.REGISTRY["lead_followup_create"]["timeout_ms"] = old_timeout
    assert out["error"] == E.E_TIMEOUT
    row = _row(cid)
    assert row["state"] == "timeout"
    assert row["decided_at"] is not None
    assert GW.count() == 0            # 超时不算成功，不推复核队列
    DS.SIM_LATENCY_MS = 0


# ---------------------------------------------------------------- 软删除 / 脱敏
def test_soft_delete_keeps_row_but_hides_it(sales, conv):
    cid = EX.execute("member_profile_get", {"member_id": "M-0001"}, sales, conv)["tool_call_id"]
    assert _store().soft_delete(cid) == 1
    assert _row(cid) is None                       # get() 过滤掉
    rows = [r for r in _store().all_rows() if r["tool_call_id"] == cid]
    assert len(rows) == 1 and rows[0]["deleted_at"] is not None   # 行还在
    assert cid not in _store().state_counts()      # 计数不算已删


def test_pii_is_masked_before_it_reaches_the_table(sales, conv):
    """库里的 result 也必须是脱敏后的——否则「回传模型才脱敏」等于库里存明文。"""
    r = EX.execute("member_profile_get", {"member_id": "M-0001"}, sales, conv)
    row = _row(r["tool_call_id"])
    stored = str(row["result"])
    assert "[PHONE]" in stored
    assert DS.MEMBER["phone"] not in stored
