# -*- coding: utf-8 -*-
import os
import sys

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.join(HERE, "pkg")
if PKG not in sys.path:
    sys.path.insert(0, PKG)

import executor as EX          # noqa: E402
import downstream_stub as DS   # noqa: E402
import gateway_stub as GW      # noqa: E402
import iam_stub as IAM         # noqa: E402
import engine as E             # noqa: E402


@pytest.fixture(autouse=True)
def clean_state():
    """每个用例前把四个桩的计数与挂起记录清干净。

    必须删空表再重建状态，不能「把上一条改成某个值」——那样会把被测口径一起改掉。
    """
    EX.reset()
    DS.SIM_LATENCY_MS = 0
    yield
    EX.reset()
    DS.SIM_LATENCY_MS = 0


@pytest.fixture
def sales():
    return EX.User("U-1001", "sales", "S-1", "业务员甲")


@pytest.fixture
def intern():
    return EX.User("U-9009", "intern", "S-9", "实习生")


@pytest.fixture
def kb_editor():
    return EX.User("U-2002", "kb_editor", "S-2", "知识库编辑")


@pytest.fixture
def conv():
    return EX.Conversation("C-UT")
