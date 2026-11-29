# -*- coding: utf-8 -*-
"""AC1：无权限用户触发只读工具时返回错误，下游接口桩调用次数为 0。

这条最容易写成假绿：如果下游桩根本没接上，「调用次数为 0」永远成立。
所以必须有正向对照——有权限的人调同一个工具，计数必须变成 1。
"""
import engine as E
import executor as EX
import downstream_stub as DS


def test_visible_role_without_permission_is_denied_and_downstream_zero(intern, conv):
    """intern 在可见角色里，但没有 member:read —— 走 IAM 那条路径。"""
    r = EX.execute("member_profile_get", {"member_id": "M-0001"}, intern, conv)
    assert r["ok"] is False
    assert r["error"] == E.E_PERMISSION_DENIED
    assert DS.call_count() == 0


def test_role_not_visible_is_tool_unavailable_and_downstream_zero(kb_editor, conv):
    r = EX.execute("member_profile_get", {"member_id": "M-0001"}, kb_editor, conv)
    assert r["ok"] is False
    assert r["error"] == E.E_TOOL_UNAVAILABLE
    assert DS.call_count() == 0


def test_unknown_disabled_killed_tools(conv):
    """用 admin 跑这三条。

    用 sales 跑会先被「角色不可见」拦住，于是「未启用」「已关停」这两条规则
    永远不会真正被触发——测试全绿，规则却没验证过（这是最典型的互相掩护）。
    """
    admin = EX.User("U-0001", "admin", "S-0")
    for name in ("no_such_tool", "beta_insight", "legacy_export"):
        r = EX.execute(name, {}, admin, conv)
        assert r["ok"] is False and r["error"] == E.E_TOOL_UNAVAILABLE, name
    assert DS.call_count() == 0


def test_positive_control_permitted_user_actually_calls_downstream(sales, conv):
    """反向对照：同样的工具、同样的参数，有权用户必须真的打到下游。

    没有这条，「0 次」可能只是桩没接上。
    """
    r = EX.execute("member_profile_get", {"member_id": "M-0001"}, sales, conv)
    assert r["ok"] is True
    assert DS.call_count() == 1


def test_service_account_cannot_act_as_user(conv):
    svc = EX.User("U-SVC", "service", "S-99")
    r = EX.execute("member_profile_get", {"member_id": "M-0001"}, svc, conv)
    assert r["ok"] is False
    assert r["error"] == E.E_PERMISSION_DENIED
    assert DS.call_count() == 0


def test_downstream_call_carries_current_user_identity(sales, conv):
    """工具内部查询必须带当前用户身份，不得用服务账号越权读取。"""
    EX.execute("member_profile_get", {"member_id": "M-0001"}, sales, conv)
    ids = [c["identity"] for c in DS.CALLS]
    assert ids == ["user:U-1001"]
    assert all("svc" not in i for i in ids)


def test_iam_is_actually_consulted(sales, conv):
    """直证 IAM 桩真的被调用过（而不是权限判断写死在 executor 里）。"""
    import iam_stub as IAM
    EX.execute("member_profile_get", {"member_id": "M-0001"}, sales, conv)
    assert len(IAM.CALLS) == 1
    assert IAM.CALLS[0]["role"] == "sales"
    assert IAM.CALLS[0]["perms"] == ("member:read",)
