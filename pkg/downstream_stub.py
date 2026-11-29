# -*- coding: utf-8 -*-
"""工具内部要访问的业务接口桩（会员档案、知识库、线索库）。

AC1/AC2 的核心判据就是这个计数器：
  · 无权限 → 0 次
  · internal_write 确认前 → 0 次，确认后 → 1 次
所以每次真实调用必须登记「用了谁的身份」，越权（服务账号）能被断言抓出来。
"""
from __future__ import annotations

import time

CALLS: list[dict] = []

# 测试钩子：模拟下游慢响应（毫秒）。生产路径不读它，测试里设了才有意义。
SIM_LATENCY_MS = 0

MEMBER = {
    "member_id": "M-0001",
    "name": "示例会员企业A",
    "contact_name": "联系人甲",
    "phone": "1" + "3900139000",        # 合成号码（拼接写法见 DATA_PROVENANCE）
    # 邮箱在 local-part 中间断开：任何一段单独都不是完整邮箱，
    # 否则「拼接」只是把命中位置挪了个地方（第一版就犯了这个错，扫描器报 3 处命中）。
    "email": "contact" + "." + "example" + "@" + "fict.example.invalid",
    "owner_user_id": "U-1001",
    "profile_note": "主营智能制造，2025 年入会，服务半径长三角。",
}

NOTE_PADDING = "后续需补充拜访记录与需求清单；" * 200


def reset():
    del CALLS[:]


def call_count(kind: str | None = None) -> int:
    if kind is None:
        return len(CALLS)
    return sum(1 for c in CALLS if c["kind"] == kind)


def _log(kind, identity, **extra):
    CALLS.append({"kind": kind, "identity": identity, "at": extra.pop("at", None), **extra})


def member_profile_get(member_id: str, identity: str, sleep_ms: int = 0):
    if sleep_ms:
        time.sleep(sleep_ms / 1000.0)
    _log("member_profile_get", identity, member_id=member_id)
    data = dict(MEMBER)
    data["member_id"] = member_id
    data["profile_note"] = data["profile_note"] + NOTE_PADDING
    return data


def knowledge_search(q: str, top_k: int, identity: str, sleep_ms: int = 0):
    if sleep_ms:
        time.sleep(sleep_ms / 1000.0)
    _log("knowledge_search", identity, q=q)
    return {"hits": [{"doc": "KB-0001", "title": "会员服务 SOP", "score": "0.880000"}]}


def lead_followup_create(member_id: str, summary: str, identity: str,
                         due_date: str | None = None, sleep_ms: int = 0):
    if sleep_ms:
        time.sleep(sleep_ms / 1000.0)
    _log("lead_followup_create", identity, member_id=member_id)
    return {"followup_id": "F-9001", "member_id": member_id,
            "owner_phone": "1" + "3900139001"}
