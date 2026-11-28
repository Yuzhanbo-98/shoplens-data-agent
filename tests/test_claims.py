from agent.claims import verify
from agent.db import QueryResult


def results():
    return {"q1": QueryResult("q1", "", ["net_sales_eur", "refund_rate", "orders"], [[79810.23, 0.015, 785]], 1, False)}


def test_refs_render_with_formats():
    v = verify("10 月净销售额 {{cell:q1.r0.net_sales_eur}} 欧元，退款率 {{cell:q1.r0.refund_rate|pct}}，"
               "共 {{cell:q1.r0.orders|int}} 单。", results(), "10 月净销售额是多少？")
    assert v.ok, v
    assert "79,810.23" in v.rendered and "1.5%" in v.rendered and "785" in v.rendered


def test_bare_number_is_rejected():
    v = verify("10 月净销售额约 80000 欧元。", results(), "10 月净销售额是多少？")
    assert not v.ok and v.bare_numbers == ["80000"]
    assert v.fabrication_rate == 1.0


def test_dates_years_and_question_numbers_are_allowed():
    v = verify("2026-10-01 到 10 月 31 日，前 3 名里第一的是 {{cell:q1.r0.orders}}，90 天窗口。",
               results(), "排前 3 的是哪些？")
    assert v.ok, v.bare_numbers


def test_missing_reference():
    v = verify("{{cell:q9.r0.x}}", results())
    assert not v.ok and v.missing


def test_list_numbering_is_not_a_claim():
    v = verify("请选一个：\n1. 最近 7 天\n2. 本月", results(), "最近卖得怎么样？")
    assert v.ok, v.bare_numbers
