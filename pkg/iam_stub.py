# -*- coding: utf-8 -*-
"""S2-IAM 的接口桩（本单【依赖】写明可先用接口桩）。

只做两件事，但两件都必须可观测：
  1) 判断「用户是否具备所需权限」与「该权限的数据范围是否覆盖」
  2) 记录调用次数与调用时携带的身份 —— 用来断言「没有越权」与「没被跳过」

为什么用 (权限, 范围) 成对建模，而不是「角色→范围集合」：
  知识库是 org 级共享，会员档案是 own 级。同一个 sales 角色对两者范围不同，
  按角色存一个范围集合就没法表达，会把「能读知识库」误判成越权。

真实对接点：把 check() 换成 IAM 的 HTTP 调用，返回结构不变。
"""
from __future__ import annotations

CALLS: list[dict] = []

# 角色 → 被授予的 (权限, 数据范围) 对
ROLE_GRANTS = {
    "sales": {("member:read", "own"), ("lead:write", "own"), ("kb:read", "org")},
    "sales_lead": {("member:read", "own"), ("member:read", "team"),
                   ("lead:write", "own"), ("kb:read", "org")},
    "kb_editor": {("kb:read", "org")},
    "admin": {("member:read", "org"), ("lead:write", "org"), ("kb:read", "org"),
              ("export:read", "org"), ("insight:read", "org")},
    # intern 在若干工具的可见角色里，但没有任何业务权限 —— AC1 用它走「角色可见、权限不足」
    "intern": set(),
    # 服务账号在批处理里确实有读权限（真实系统就是这样）。所以「不得代表用户在对话里
    # 读业务数据」这条守卫必须是独立判断——只靠「没授权」拦不住它，那段判断也就是死代码。
    "service": {("member:read", "own"), ("member:read", "org"), ("kb:read", "org")},
}


def reset():
    del CALLS[:]


def check(user, required_permissions, data_scope):
    """返回 (ok, reason)。reason 只用于错误信息，不参与判定。"""
    CALLS.append({"user_id": getattr(user, "user_id", None),
                  "role": getattr(user, "role", None),
                  "perms": tuple(required_permissions),
                  "scope": data_scope})
    role = getattr(user, "role", None)
    if role in ("service", "svc_account", "system"):
        # 服务账号不得代表用户读业务数据；这条与 engine.ALLOW_SERVICE_ACCOUNT_FALLBACK 联动
        return False, "service_account_cannot_act_as_user"
    grants = ROLE_GRANTS.get(role, set())
    missing = [p for p in required_permissions if (p, data_scope) not in grants]
    if missing:
        return False, "missing_permission:%s@%s" % (",".join(sorted(missing)), data_scope)
    return True, "ok"

# ---------------------------------------------------------------- HTTP 会话解析
# 真实系统里 token 由 IAM 签发与校验；这里给固定表，只为让「只允许会话本人确认」
# 这条守卫在 HTTP 层可被真实验证（没这张表，接口层测试只能自己造身份，等于自证）。
# 键是 token，值是 IAM 解析出来的会话：user_id + session_id + role。
TOKENS = {
    # 同一个人、两个不同会话 —— 用来验证「同一人不同会话也不能确认」
    "tok-sales-0001": {"user_id": "U-1001", "session_id": "S-1",
                       "role": "sales", "display_name": "业务员甲"},
    "tok-sales-0001-other": {"user_id": "U-1001", "session_id": "S-77",
                             "role": "sales", "display_name": "业务员甲"},
    # 同角色、不同人
    "tok-sales-0002": {"user_id": "U-1002", "session_id": "S-1",
                       "role": "sales", "display_name": "业务员乙"},
}


def resolve_token(token):
    """返回会话 dict 或 None。真实对接点：换成 IAM 的 /introspect 调用。"""
    return TOKENS.get((token or "").strip())
