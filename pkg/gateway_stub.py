# -*- coding: utf-8 -*-
"""S5-GW 的接口桩：模型网关 + AI 复核队列（本单【依赖】写明可先用接口桩）。

本单只用到复核队列的「入队」这一个动作，但入队次数必须可观测 ——
AC2 要求 internal_write 执行后「产生复核队列条目」。
"""
from __future__ import annotations

QUEUE: list[dict] = []


def reset():
    del QUEUE[:]


def push_review(item: dict) -> dict:
    QUEUE.append(dict(item))
    return item


def count() -> int:
    return len(QUEUE)
