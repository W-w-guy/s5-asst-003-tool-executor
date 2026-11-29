# -*- coding: utf-8 -*-
"""AC2：internal_write 在用户确认前下游调用次数为 0，确认后为 1，并产生复核队列条目。"""
import engine as E
import executor as EX
import downstream_stub as DS
import gateway_stub as GW

ARGS = {"member_id": "M-0001", "summary": "电话沟通需求，约下周拜访"}


def test_write_not_executed_before_confirm(sales, conv):
    r = EX.execute("lead_followup_create", ARGS, sales, conv)
    assert r["ok"] is True
    assert r["state"] == "awaiting_confirmation"
    assert DS.call_count() == 0
    assert GW.count() == 0


def test_card_contains_readable_summary_and_affected_object(sales, conv):
    r = EX.execute("lead_followup_create", ARGS, sales, conv)
    card = r["card"]
    assert card["tool_name"] == "lead_followup_create"
    assert "新建招商线索跟进" in card["summary"]
    assert "member_id=M-0001" in card["summary"]
    assert card["affected"] == [{"type": "member", "id": "M-0001"}]


def test_confirm_executes_once_and_pushes_review_queue(sales, conv):
    r = EX.execute("lead_followup_create", ARGS, sales, conv)
    before = DS.call_count()
    c = EX.confirm(r["tool_call_id"], sales)
    assert c["ok"] is True and c["state"] == "executed"
    assert before == 0
    assert DS.call_count() == 1
    assert GW.count() == 1
    assert GW.QUEUE[0]["tool_name"] == "lead_followup_create"
    assert GW.QUEUE[0]["user_id"] == "U-1001"


def test_reject_never_executes(sales, conv):
    r = EX.execute("lead_followup_create", ARGS, sales, conv)
    j = EX.reject(r["tool_call_id"], sales)
    assert j["state"] == "rejected"
    assert DS.call_count() == 0
    assert GW.count() == 0


def test_only_the_session_owner_may_decide(sales, conv, kb_editor):
    r = EX.execute("lead_followup_create", ARGS, sales, conv)
    other_user = EX.User("U-2002", "sales", "S-1")     # 同角色、不同人
    assert EX.confirm(r["tool_call_id"], other_user)["error"] == E.E_CONFIRM_NOT_OWNER
    other_session = EX.User("U-1001", "sales", "S-77")  # 同一人、不同会话
    assert EX.confirm(r["tool_call_id"], other_session)["error"] == E.E_CONFIRM_NOT_OWNER
    assert DS.call_count() == 0


def test_confirm_expires_after_ten_minutes(sales):
    """边界两侧各一条：599 秒仍可确认，601 秒必须过期。

    两条用不同的会话，避免预算与纠正计数互相影响；中途不要 reset，
    否则会把前面那条「真的执行了」的证据一起清掉（这条一开始就写错过）。
    """
    c1 = EX.Conversation("C-TTL-1")
    r1 = EX.execute("lead_followup_create", ARGS, sales, c1)
    created1 = EX.PENDING[r1["tool_call_id"]]["created_at"]
    assert EX.confirm(r1["tool_call_id"], sales, now=created1 + 599)["ok"] is True
    assert DS.call_count() == 1

    c2 = EX.Conversation("C-TTL-2")
    r2 = EX.execute("lead_followup_create", ARGS, sales, c2)
    created2 = EX.PENDING[r2["tool_call_id"]]["created_at"]
    j = EX.confirm(r2["tool_call_id"], sales, now=created2 + 601)
    assert j["ok"] is False and j["error"] == E.E_CONFIRM_EXPIRED
    assert EX.PENDING[r2["tool_call_id"]]["state"] == "expired"
    assert DS.call_count() == 1   # 过期的这条一次都没执行


def test_double_confirm_rejected(sales, conv):
    r = EX.execute("lead_followup_create", ARGS, sales, conv)
    assert EX.confirm(r["tool_call_id"], sales)["ok"] is True
    again = EX.confirm(r["tool_call_id"], sales)
    assert again["ok"] is False and again["error"] == E.E_ALREADY_DECIDED
    assert DS.call_count() == 1


def test_write_result_is_masked_before_returned_to_model(sales, conv):
    """写入工具的结果里带 owner_phone，回传模型前必须已脱敏。"""
    r = EX.execute("lead_followup_create", ARGS, sales, conv)
    c = EX.confirm(r["tool_call_id"], sales)
    assert c["result"]["followup_id"] == "F-9001"
    assert "3900139001" not in c["model_text"]
    assert "[PHONE]" in c["model_text"]
