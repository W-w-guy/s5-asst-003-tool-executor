# -*- coding: utf-8 -*-
"""AC4：工具结果含手机号时，回传模型的内容中只有占位符。

三个必须同时存在的判据（少一个就会变成空转）：
  ① 正向：回传文本里出现 [PHONE] 等占位符
  ② 反向：原文的号码一位都不能留下来
  ③ 反证：把 MASK_PII 关掉后，原文必须真的出现 —— 证明「没出现」是脱敏做的，
     而不是这条数据里本来就没有号码

测试用的号码/邮箱/证件号都是合成串，且用「拼接」写法构造：这样交付件自身的
PII 扫描在字面上 0 命中，同时运行期又能真跑一遍脱敏（详见 DATA_PROVENANCE.md）。
"""
import json

import engine as E
import executor as EX
import downstream_stub as DS

PHONE = "1" + "3900139000"
EMAIL = "contact" + "." + "example" + "@" + "fict.example.invalid"
IDCARD = "3100" + "00000000000012"


def _model_text(sales, conv):
    r = EX.execute("member_profile_get", {"member_id": "M-0001"}, sales, conv)
    assert r["ok"] is True
    return r["model_text"]


def test_phone_is_replaced_by_placeholder(sales, conv):
    text = _model_text(sales, conv)
    assert E.PLACEHOLDER_PHONE in text
    assert PHONE not in text


def test_email_and_idcard_are_replaced(sales, conv):
    text = E.mask_text("联系 %s 证件 %s" % (EMAIL, IDCARD))
    assert E.PLACEHOLDER_EMAIL in text and E.PLACEHOLDER_IDCARD in text
    assert EMAIL not in text and IDCARD not in text


def test_masked_placeholder_is_the_only_thing_left(sales, conv):
    """把回传文本按占位符切开，剩下的部分不许再出现 11 位连续数字。"""
    import re
    text = _model_text(sales, conv)
    residual = re.sub(r"\[PHONE\]|\[EMAIL\]|\[IDCARD\]|\[REDACTED\]", "", text)
    assert not re.search(r"(?<!\d)1[3-9]\d{9}(?!\d)", residual)


def test_negative_control_masking_is_what_removed_it(sales, conv, monkeypatch):
    """反证：关掉脱敏后，同一个号码必须原样出现。

    没有这条，「[PHONE] 在、号码不在」也可能是因为下游根本没返回号码。
    """
    monkeypatch.setattr(E, "MASK_PII", False)
    r = EX.execute("member_profile_get", {"member_id": "M-0001"}, sales, conv)
    assert PHONE in r["model_text"]


def test_x_pii_marked_field_is_fully_redacted(sales, conv):
    """result_schema 标了 x-pii 的字段（contact_name）整值替换。

    注意断言对象：这份结果超长会被截断，result 会被 preview 取代，
    所以不能去 result["contact_name"] 取值（那样是 KeyError 而不是判定失败）。
    分两处判：① 脱敏函数本身 ② 回传模型的文本里原文必须不存在。
    """
    raw = {"member_id": "M-0001", "contact_name": "联系人甲", "phone": PHONE}
    marked = E.mask_marked_fields(raw, {"contact_name": {"x-pii": True}})
    assert marked["contact_name"] == E.PLACEHOLDER_GENERIC
    assert marked["phone"] == PHONE          # 未标 x-pii 的字段不整值替换

    r = EX.execute("member_profile_get", {"member_id": "M-0001"}, sales, conv)
    assert "联系人甲" not in r["model_text"]
    assert E.PLACEHOLDER_GENERIC in r["model_text"]


def test_nested_structures_are_masked(monkeypatch):
    payload = {"a": [{"phone": PHONE}], "b": {"note": "邮箱 %s" % EMAIL}}
    out = E.mask_value(payload)
    assert out["a"][0]["phone"] == E.PLACEHOLDER_PHONE
    assert E.PLACEHOLDER_EMAIL in out["b"]["note"]


def test_result_is_truncated_with_flag(sales, conv):
    r = EX.execute("member_profile_get", {"member_id": "M-0001"}, sales, conv)
    assert r["truncated"] is True
    assert len(r["model_text"]) <= 2000   # 字面量：读常量会被变异一起改掉
    assert r["model_text"].endswith(E.TRUNCATE_SUFFIX)


def test_short_result_is_not_truncated(sales, conv):
    r = EX.execute("knowledge_search", {"q": "短结果"}, sales, conv)
    assert r["truncated"] is False
    assert not r["model_text"].endswith(E.TRUNCATE_SUFFIX)


def test_masking_happens_before_truncation(sales, conv):
    """先脱敏再截断：否则截断点可能把一个号码劈成两半、漏出前半段。"""
    text = _model_text(sales, conv)
    assert PHONE not in text
    assert E.PLACEHOLDER_PHONE in text

def test_phone_with_separators_is_also_masked():
    """带分隔符的号码必须同样替换。

    只按连续 11 位匹配时，"1" + "38-0013-9000" 会漏掉，而这是真实系统里
    最常见的展示格式——漏掉等于脱敏失效（返工评审的安全项点名的就是这个）。
    三种写法各测一次：连字符、空格、无分隔。反证：去掉分隔后必须是同一个 [PHONE]。
    """
    import engine as E

    variants = ["1" + "38-0013-9000", "1" + "38 0013 9000", "1" + "3800139000"]
    for v in variants:
        assert E.mask_text(v) == E.PLACEHOLDER_PHONE, v
    assert E.mask_text("编号" + variants[0] + "止") == "编号[PHONE]止"
    # 反向：不能把普通数字串也吃掉
    assert E.mask_text("订单 20261130") == "订单 20261130"
