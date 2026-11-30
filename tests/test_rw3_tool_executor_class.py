# -*- coding: utf-8 -*-
"""补齐项 3／3：订单点名的 ToolExecutor.execute(tool_name, args, user, conversation)。

返工前的实现是 pkg/executor.py 的模块级函数，没有 ToolExecutor 类。这一组用例
锁住三件事：① 类与方法的签名就是订单写的那个顺序；② 按订单写法调用真的能跑通
并落库；③ 模块级同名函数是转发到默认实例，不是第二份实现（两套逻辑迟早会漂）。
"""
import inspect

import executor as EX


class RecordingStore:
    """只记录、不落库的存储：用来证明 store 注入点真的接在业务路径上。"""

    def __init__(self):
        self.rows = []

    def insert(self, rec):
        self.rows.append(rec)
        return dict(rec)

    def get(self, key):
        return None

    def transition(self, key, to_state, **fields):
        return None

    def reset_table(self):
        self.rows.clear()


def test_class_signature_matches_order_text():
    assert inspect.isclass(EX.ToolExecutor)
    sig = inspect.signature(EX.ToolExecutor.execute)
    assert list(sig.parameters) == ["self", "tool_name", "args", "user",
                                    "conversation"]
    # 模块级同名函数的参数顺序必须一致（少一个 self）
    assert list(inspect.signature(EX.execute).parameters) == [
        "tool_name", "args", "user", "conversation"]


def test_order_style_call_works_and_persists(sales, conv):
    ex = EX.ToolExecutor()
    out = ex.execute("member_profile_get", {"member_id": "M-0001"}, sales, conv)
    assert out["ok"] is True and out["state"] == "executed"
    row = ex.store.get(out["tool_call_id"])
    assert row["state"] == "executed" and row["created_by"] == "U-1001"


def test_injected_store_receives_the_row_and_db_stays_clean(sales, conv):
    ex = EX.default_executor()
    before = len(ex.store.all_rows())
    rec = RecordingStore()
    other = EX.ToolExecutor(store=rec)
    out = other.execute("knowledge_search", {"q": "会员"}, sales, conv)
    assert out["ok"] is True
    assert len(rec.rows) == 1
    assert rec.rows[0]["state"] == "executed"
    assert rec.rows[0]["tool_name"] == "knowledge_search"
    assert len(ex.store.all_rows()) == before        # 默认库没被写入


def test_module_level_execute_forwards_to_default_executor(sales, conv):
    """转发而不是并行实现：把默认执行器换成记录型，模块级函数必须走它。"""
    old = EX.default_executor()
    rec = RecordingStore()
    EX.set_default_executor(EX.ToolExecutor(store=rec))
    try:
        out = EX.execute("knowledge_search", {"q": "会员"}, sales, conv)
        assert out["ok"] is True
        assert len(rec.rows) == 1
        assert rec.rows[0]["tool_name"] == "knowledge_search"
    finally:
        EX.set_default_executor(old)


def test_reset_clears_mirror_and_table(sales, conv):
    EX.execute("lead_followup_create",
               {"member_id": "M-0001", "summary": "测试"}, sales, conv)
    assert EX.PENDING and EX.default_executor().store.all_rows()
    EX.reset()
    assert EX.PENDING == {}
    assert EX.default_executor().store.all_rows() == []
