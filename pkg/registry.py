# -*- coding: utf-8 -*-
"""工具注册表：名称、类型、可见角色、所需权限、参数 schema、结果 schema。

字段口径（对应【本单范围】①②）：
  enabled / killed      工具不存在、未启用、被关停 → TOOL_UNAVAILABLE
  visible_roles         当前用户角色不在其中 → TOOL_UNAVAILABLE（不是 PERMISSION_DENIED）
  required_permissions  交给 IAM 校验，失败 → PERMISSION_DENIED
  data_scope            数据范围（own / org / all），一并交给 IAM
  kind                  read_only | internal_write
  timeout_ms            超过即中止并记 timeout
"""
from __future__ import annotations

REGISTRY: dict[str, dict] = {
    # ---------- 只读示例工具 ----------
    "member_profile_get": {
        "name": "member_profile_get",
        "title": "读取会员档案",
        "kind": "read_only", "writes_business_data": False,
        "enabled": True,
        "killed": False,
        # service 也放进可见角色：它在注册表层面「看得到」，但 IAM 禁止服务账号
        # 代表用户读业务数据 —— 「不得用服务账号越权读取」这条守卫因此在运行期可达，
        # 而不是永远被前面的可见性检查短路（短路掉就等于这条规则从没被测过）。
        "visible_roles": ("intern", "sales", "sales_lead", "admin", "service"),
        "required_permissions": ("member:read",),
        "data_scope": "own",
        "timeout_ms": 3000,
        "params_schema": {
            "type": "object",
            "required": ["member_id"],
            "properties": {
                "member_id": {"type": "string", "pattern": r"^M-\d{4}$"},
            },
            "additionalProperties": False,
        },
        "result_schema": {
            "member_id": {},
            "name": {},
            "contact_name": {"x-pii": True},
            "phone": {},
            "email": {},
            "owner_user_id": {},
            "profile_note": {},
        },
    },
    "knowledge_search": {
        "name": "knowledge_search",
        "title": "知识库检索",
        "kind": "read_only", "writes_business_data": False,
        "enabled": True,
        "killed": False,
        "visible_roles": ("sales", "sales_lead", "admin", "kb_editor"),
        "required_permissions": ("kb:read",),
        "data_scope": "org",
        "timeout_ms": 3000,
        "params_schema": {
            "type": "object",
            "required": ["q"],
            "properties": {"q": {"type": "string", "minLength": 1},
                           "top_k": {"type": "integer", "minimum": 1, "maximum": 20}},
            "additionalProperties": False,
        },
        "result_schema": {"hits": {}},
    },
    # ---------- 内部写入示例工具 ----------
    "lead_followup_create": {
        "name": "lead_followup_create",
        "title": "新建招商线索跟进",
        "kind": "internal_write", "writes_business_data": True,
        "enabled": True,
        "killed": False,
        "visible_roles": ("sales", "sales_lead"),
        "required_permissions": ("lead:write",),
        "data_scope": "own",
        "timeout_ms": 3000,
        "params_schema": {
            "type": "object",
            "required": ["member_id", "summary"],
            "properties": {
                "member_id": {"type": "string", "pattern": r"^M-\d{4}$"},
                "summary": {"type": "string", "minLength": 2, "maxLength": 200},
                "due_date": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
            },
            "additionalProperties": False,
        },
        "result_schema": {"followup_id": {}, "member_id": {}, "owner_phone": {}},
    },
    # 关停 / 未启用 各一个，用来证明 TOOL_UNAVAILABLE 的两条分支
    "legacy_export": {
        "name": "legacy_export", "title": "旧版导出", "kind": "read_only", "writes_business_data": False, "writes_business_data": False,
        "enabled": True, "killed": True,
        "visible_roles": ("admin",), "required_permissions": ("export:read",),
        "data_scope": "org", "timeout_ms": 3000,
        "params_schema": {"type": "object", "required": [], "properties": {}},
        "result_schema": {},
    },
    "beta_insight": {
        "name": "beta_insight", "title": "内测洞察", "kind": "read_only", "writes_business_data": False,
        "enabled": False, "killed": False,
        "visible_roles": ("admin",), "required_permissions": ("insight:read",),
        "data_scope": "org", "timeout_ms": 3000,
        "params_schema": {"type": "object", "required": [], "properties": {}},
        "result_schema": {},
    },
}


def get(tool_name: str):
    return REGISTRY.get(tool_name)
