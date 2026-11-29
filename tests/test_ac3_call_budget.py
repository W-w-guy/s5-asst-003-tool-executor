# -*- coding: utf-8 -*-
"""AC3：单轮第 6 次工具调用被拒绝执行。

同时覆盖两条容易互相掩护的口径：
  · 预算是「每轮对话」的，换一个 Conversation 必须重新计数
  · 参数纠正只有 1 次，第 2 次失败必须放弃（不是无限重试）
"""
import engine as E
import executor as EX
import downstream_stub as DS


def test_sixth_call_in_one_turn_is_rejected(sales, conv):
    results = []
    for _ in range(6):
        results.append(EX.execute("knowledge_search", {"q": "会员服务", "top_k": 3},
                                  sales, conv))
    assert [r["ok"] for r in results] == [True] * 5 + [False]
    assert results[5]["error"] == E.E_BUDGET_EXCEEDED
    # 第 6 次被拒 → 下游只被打过 5 次
    assert DS.call_count() == 5


def test_budget_is_per_conversation(sales):
    c1 = EX.Conversation("C-A")
    for _ in range(5):
        EX.execute("knowledge_search", {"q": "x"}, sales, c1)
    assert EX.execute("knowledge_search", {"q": "x"}, sales, c1)["error"] ==         E.E_BUDGET_EXCEEDED
    c2 = EX.Conversation("C-B")
    assert EX.execute("knowledge_search", {"q": "x"}, sales, c2)["ok"] is True


def test_budget_counts_attempts_including_denied_ones(sales, conv, kb_editor):
    """被拒的调用也占一次尝试——口径写在 README，这里锁住它。

    不锁的话，「预算」会变成「成功次数」的上限，模型可以无限试错。
    """
    for _ in range(5):
        EX.execute("member_profile_get", {"member_id": "M-0001"}, kb_editor, conv)
    r = EX.execute("member_profile_get", {"member_id": "M-0001"}, kb_editor, conv)
    assert r["error"] == E.E_BUDGET_EXCEEDED


def test_arg_error_returns_once_for_correction(sales, conv):
    r1 = EX.execute("member_profile_get", {"member_id": "BAD"}, sales, conv)
    assert r1["ok"] is False and r1["error"] == E.E_INVALID_ARGS
    assert r1.get("correction_exhausted") is None
    assert DS.call_count() == 0
    r2 = EX.execute("member_profile_get", {"member_id": "BAD-2"}, sales, conv)
    assert r2["error"] == E.E_INVALID_ARGS
    assert r2["correction_exhausted"] is True


def test_arg_error_details_are_returned_to_model(sales, conv):
    r = EX.execute("member_profile_get", {"member_id": "M-1"}, sales, conv)
    assert r["ok"] is False
    assert any("不符合格式" in e for e in r["arg_errors"])
    r2 = EX.execute("member_profile_get", {"member_id": "M-0001", "extra": 1},
                    sales, conv)
    assert any("多余参数" in e for e in r2["arg_errors"])


def test_correction_resets_on_new_conversation(sales, conv):
    EX.execute("member_profile_get", {"member_id": "BAD"}, sales, conv)
    c2 = EX.Conversation("C-NEW")
    r = EX.execute("member_profile_get", {"member_id": "BAD"}, sales, c2)
    assert "correction_exhausted" not in r


def test_timeout_aborts_and_is_logged(sales, conv):
    DS.SIM_LATENCY_MS = 4000
    r = EX.execute("knowledge_search", {"q": "慢查询"}, sales, conv)
    assert r["ok"] is False
    assert r["error"] == E.E_TIMEOUT
    assert any(x["state"] == "timeout" for x in EX.CALL_LOG)


def test_fast_call_is_not_flagged_as_timeout(sales, conv):
    DS.SIM_LATENCY_MS = 10
    r = EX.execute("knowledge_search", {"q": "快查询"}, sales, conv)
    assert r["ok"] is True
    assert not any(x["state"] == "timeout" for x in EX.CALL_LOG)
