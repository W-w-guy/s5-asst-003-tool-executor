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

def test_every_tool_declares_side_effect_flag():
    """每个工具都必须显式声明 writes_business_data，且与 kind 自洽。

    这条是「只读不写」的结构性保证：只写 kind="read_only" 是名义标注，
    工具完全可能被误标成只读从而绕开确认流程。声明两处再互相校验才拦得住。
    """
    import engine as E
    import registry as REG

    assert REG.REGISTRY, "注册表为空"
    for name, tool in REG.REGISTRY.items():
        assert "writes_business_data" in tool, name
        assert E.kind_conflict(tool) is None, (name, E.kind_conflict(tool))
    # 至少各有一个，否则这两条分支都没数据能走到
    kinds = {t["kind"] for t in REG.REGISTRY.values()}
    assert kinds == {"read_only", "internal_write"}


def test_mislabelled_read_only_tool_is_refused_and_downstream_untouched(sales, conv):
    """把写入工具误标成 read_only：必须被拒，且下游一次都不被调用。

    这条是上面那条自洽断言的运行期反证——证明「声明校验」真的接在执行链上，
    而不是只在测试里读了一下字段。
    """
    import engine as E
    import registry as REG
    import downstream_stub as DS

    tool = REG.REGISTRY["lead_followup_create"]
    old_kind = tool["kind"]
    tool["kind"] = "read_only"                 # 误标：会写，却声称只读
    try:
        r = EX.execute("lead_followup_create",
                       {"member_id": "M-0001", "summary": "测试"}, sales, conv)
        assert r["error"] == E.E_KIND_CONFLICT, r
        assert DS.call_count() == 0
        assert EX.PENDING == {}
    finally:
        tool["kind"] = old_kind

    # 反证：还原后同一次调用立刻恢复正常（挂起等确认）
    r2 = EX.execute("lead_followup_create",
                    {"member_id": "M-0001", "summary": "测试"}, sales, conv)
    assert r2["state"] == "awaiting_confirmation"
    assert DS.call_count() == 0                # 仍未执行，符合 internal_write 语义


def test_read_only_tool_declaring_writes_is_also_refused(sales, conv):
    """反向误标：声明会写业务的工具被标成 internal_write 但不写，同样拒。

    否则用户会为一个根本不会写数据的调用白点一次确认。
    """
    import engine as E
    import registry as REG

    tool = REG.REGISTRY["member_profile_get"]
    old = tool["writes_business_data"]
    tool["writes_business_data"] = True        # 误标：只读工具声称会写
    try:
        r = EX.execute("member_profile_get", {"member_id": "M-0001"}, sales, conv)
        assert r["error"] == E.E_KIND_CONFLICT, r
    finally:
        tool["writes_business_data"] = old
