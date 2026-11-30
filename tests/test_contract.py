# -*- coding: utf-8 -*-
"""契约与边界：审计列/错误码/工具注册表自洽、以及「不该发生」的反向用例。"""
import json

import engine as E
import executor as EX
import registry as REG
import downstream_stub as DS


def test_every_tool_declares_required_keys():
    need = {"name", "title", "kind", "enabled", "visible_roles",
            "required_permissions", "data_scope", "params_schema"}
    for name, t in REG.REGISTRY.items():
        assert need <= set(t), name
        assert t["kind"] in ("read_only", "internal_write"), name
        assert t["name"] == name


def test_error_codes_are_stable():
    """错误码是给模型看的契约，改名等于破坏对接。逐个点名，不许只判非空。"""
    codes = {E.E_TOOL_UNAVAILABLE: "TOOL_UNAVAILABLE",
             E.E_PERMISSION_DENIED: "PERMISSION_DENIED",
             E.E_INVALID_ARGS: "INVALID_ARGS",
             E.E_TIMEOUT: "TIMEOUT",
             E.E_BUDGET_EXCEEDED: "TOOL_CALL_BUDGET_EXCEEDED",
             E.E_CONFIRM_EXPIRED: "CONFIRM_EXPIRED",
             E.E_CONFIRM_NOT_OWNER: "CONFIRM_NOT_OWNER",
             E.E_ALREADY_DECIDED: "ALREADY_DECIDED"}
    for got, want in codes.items():
        assert got == want


def test_pii_patterns_have_placeholders():
    """四条规则：手机号（含分隔符写法）、手机号（连续 11 位）、邮箱、身份证。

    条数写死是有意的：新增或删掉一条规则都必须同时改这里，否则脱敏能力
    悄悄变化而没人发现。
    """
    pats = E.pii_patterns()
    assert [p[0] for p in pats] == ["phone_sep", "phone", "email", "idcard"]
    for name, rx, ph in pats:
        assert ph.startswith("[") and ph.endswith("]"), name
        assert rx.pattern, name


def test_truncate_boundary_exact():
    """恰好等于上限不截断，多一个字符才截断 —— 边界写死，不用「大约」。"""
    payload = {"k": "x" * 10}
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    n = len(text)
    _p, t1, trunc1 = E.truncate_payload(payload, limit=n)
    assert trunc1 is False and t1 == text
    _p2, t2, trunc2 = E.truncate_payload(payload, limit=n - 1)
    assert trunc2 is True and t2.endswith(E.TRUNCATE_SUFFIX)


def test_pending_record_is_not_executed_twice_via_two_conversations(sales, conv):
    a = {"member_id": "M-0001", "summary": "同一笔"}
    r = EX.execute("lead_followup_create", a, sales, conv)
    EX.confirm(r["tool_call_id"], sales)
    c2 = EX.Conversation("C-OTHER")
    r2 = EX.execute("lead_followup_create", a, sales, c2)
    assert r2["tool_call_id"] != r["tool_call_id"]
    EX.reject(r2["tool_call_id"], sales)
    assert DS.call_count() == 1


def test_execute_rejects_float_amount_style_inputs(sales, conv):
    """engine.dec 明确拒绝 float（末位必须可控）——这条口径本身也要测。"""
    import pytest
    with pytest.raises(TypeError):
        E.dec(0.1)


def test_call_log_has_entry_per_attempt(sales, conv, kb_editor):
    EX.execute("knowledge_search", {"q": "a"}, sales, conv)
    EX.execute("member_profile_get", {"member_id": "M-0001"}, kb_editor, conv)
    assert len(EX.CALL_LOG) == 1     # 被拒的那次不产生执行日志


def test_identity_never_falls_back_to_service_account(sales, conv):
    """当前用户身份必须原样下传；即使 user_id 为空也不许回落到 svc_account。

    engine.ALLOW_SERVICE_ACCOUNT_FALLBACK 默认 False 是这条口径的唯一开关，
    所以这里必须真的走一遍：把 user_id 置空，看下游收到的是什么身份。
    """
    anon = EX.User("", "sales", "S-EMPTY")
    r = EX.execute("member_profile_get", {"member_id": "M-0001"}, anon, conv)
    assert r["ok"] is True
    assert DS.CALLS[-1]["identity"] == "user:"
    assert "svc" not in DS.CALLS[-1]["identity"]
