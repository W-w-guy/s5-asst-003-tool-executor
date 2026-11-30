# -*- coding: utf-8 -*-
"""补齐项 1／3：订单点名的两个 HTTP 确认接口（【本单范围】⑤）。

为什么函数层做对了还要有接口层用例：
  AC1~AC4 验的是 execute/confirm 这些函数。函数层正确不等于接口层正确——
  身份从哪里来、越权返回什么状态码、同一个人换个会话能不能确认、重复点确认
  会不会执行两次、记录的 created_at 已是十几分钟前时接口怎么答，都是接口层的事。
"""
import pytest
from fastapi.testclient import TestClient

import api as API
import db as DB
import downstream_stub as DS
import engine as E
import executor as EX
import gateway_stub as GW

ARGS = {"member_id": "M-0001", "summary": "电话沟通需求，约下周拜访"}
TOK_OWNER = {"Authorization": "Bearer tok-sales-0001"}
TOK_OTHER_USER = {"Authorization": "Bearer tok-sales-0002"}
TOK_OTHER_SESSION = {"Authorization": "Bearer tok-sales-0001-other"}


@pytest.fixture
def client():
    return TestClient(API.create_app())


@pytest.fixture
def pending(sales, conv):
    r = EX.execute("lead_followup_create", ARGS, sales, conv)
    assert r["state"] == "awaiting_confirmation"
    return r["tool_call_id"]


def _store():
    return EX.default_executor().store


# ---------------------------------------------------------------- 正常路径
def test_confirm_by_session_owner_returns_200_and_executes_once(client, pending):
    resp = client.post("/api/assistant/tool-calls/%s/confirm" % pending,
                       headers=TOK_OWNER)
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True and body["state"] == "executed"
    assert DS.call_count() == 1
    assert GW.count() == 1
    assert _store().get(pending)["state"] == "executed"


def test_reject_by_session_owner_returns_200_and_never_executes(client, pending):
    resp = client.post("/api/assistant/tool-calls/%s/reject" % pending,
                       headers=TOK_OWNER)
    assert resp.status_code == 200
    assert resp.json()["state"] == "rejected"
    assert DS.call_count() == 0
    assert GW.count() == 0
    assert _store().get(pending)["state"] == "rejected"


# ---------------------------------------------------------------- 越权
def test_other_user_gets_403_and_nothing_executes(client, pending):
    resp = client.post("/api/assistant/tool-calls/%s/confirm" % pending,
                       headers=TOK_OTHER_USER)
    assert resp.status_code == 403
    assert resp.json()["error"] == E.E_CONFIRM_NOT_OWNER
    assert DS.call_count() == 0
    assert _store().get(pending)["state"] == "awaiting_confirmation"


def test_same_user_other_session_gets_403(client, pending):
    """同一个人换会话也必须拒绝——身份不只是 user_id，还绑会话。"""
    resp = client.post("/api/assistant/tool-calls/%s/confirm" % pending,
                       headers=TOK_OTHER_SESSION)
    assert resp.status_code == 403
    assert resp.json()["error"] == E.E_CONFIRM_NOT_OWNER
    assert DS.call_count() == 0
    assert _store().get(pending)["state"] == "awaiting_confirmation"


def test_missing_or_invalid_token_is_401(client, pending):
    assert client.post("/api/assistant/tool-calls/%s/confirm" % pending).status_code == 401
    bad = {"Authorization": "Bearer not-a-token"}
    r2 = client.post("/api/assistant/tool-calls/%s/confirm" % pending, headers=bad)
    assert r2.status_code == 401
    assert r2.json()["detail"]["error"] == "UNAUTHENTICATED"
    assert DS.call_count() == 0


# ---------------------------------------------------------------- 过期 / 重复 / 不存在
def test_expired_call_returns_410_and_is_marked_expired(client, pending, backdate):
    backdate(pending, 601)
    resp = client.post("/api/assistant/tool-calls/%s/confirm" % pending,
                       headers=TOK_OWNER)
    assert resp.status_code == 410
    assert resp.json()["error"] == E.E_CONFIRM_EXPIRED
    row = _store().get(pending)
    assert row["state"] == "expired" and row["decided_at"] is not None
    assert DS.call_count() == 0


def test_599_seconds_is_still_confirmable(client, pending, backdate):
    """边界另一侧：599 秒必须还能确认，否则「10 分钟」被写小就没人发现。"""
    backdate(pending, 599)
    resp = client.post("/api/assistant/tool-calls/%s/confirm" % pending,
                       headers=TOK_OWNER)
    assert resp.status_code == 200
    assert DS.call_count() == 1


def test_second_confirm_returns_409_and_does_not_execute_again(client, pending):
    first = client.post("/api/assistant/tool-calls/%s/confirm" % pending,
                        headers=TOK_OWNER)
    assert first.status_code == 200
    second = client.post("/api/assistant/tool-calls/%s/confirm" % pending,
                         headers=TOK_OWNER)
    assert second.status_code == 409
    assert second.json()["error"] == E.E_ALREADY_DECIDED
    assert DS.call_count() == 1          # 关键：没有第二次下游调用
    assert GW.count() == 1


def test_unknown_call_id_returns_404(client):
    resp = client.post("/api/assistant/tool-calls/TC-notexist/confirm",
                       headers=TOK_OWNER)
    assert resp.status_code == 404
    assert resp.json()["error"] == E.E_TOOL_UNAVAILABLE


def test_soft_deleted_call_is_404_not_confirmable(client, pending):
    """软删除后「读不到」与「没这条」在调用方看来必须一致。"""
    assert _store().soft_delete(pending) == 1
    resp = client.post("/api/assistant/tool-calls/%s/confirm" % pending,
                       headers=TOK_OWNER)
    assert resp.status_code == 404
    assert DS.call_count() == 0


def test_error_code_to_status_mapping_is_stable():
    assert API.ERROR_STATUS == {
        E.E_CONFIRM_NOT_OWNER: 403,
        E.E_CONFIRM_EXPIRED: 410,
        E.E_ALREADY_DECIDED: 409,
        E.E_TOOL_UNAVAILABLE: 404,
    }
    assert API.status_of(None) == 200
    assert API.status_of("SOMETHING_ELSE") == API.DEFAULT_ERROR_STATUS == 400
