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


def test_more_date_forms_and_row_counts():
    v = verify("11/1 到 11/7，9、10、11 月里共 1 行结果：{{cell:q1.r0.orders}}", results(), "")
    assert v.ok, v.bare_numbers


def test_pct_on_percent_column_is_rejected():
    rs = {"q1": QueryResult("q1", "", ["growth_pct"], [[39.7]], 1, False)}
    v = verify("增长 {{cell:q1.r0.growth_pct|pct}}", rs)
    assert not v.ok and v.misformatted


def test_month_names_product_names_and_trivial_constants():
    text = ("Daily sales for 1–7 November, i.e. Nov 1–7; 1 de noviembre. "
            "Waterproof Travel Backpack 30L, Yoga Mat 6mm. 净额为 0，已乘 100。{{cell:q1.r0.orders}}")
    v = verify(text, results(), "")
    assert v.ok, v.bare_numbers


def test_real_bare_number_still_caught():
    v = verify("Sales were 4,321 EUR. {{cell:q1.r0.orders}}", results(), "")
    assert v.bare_numbers == ["4,321"]


def test_bare_number_before_cjk_unit_caught():
    v = verify("共 785个订单。{{cell:q1.r0.orders}}", results(), "")
    assert v.bare_numbers == ["785"]


def test_month_then_year_not_split():
    v = verify("October 2026 orders by channel: {{cell:q1.r0.orders}}", results(), "")
    assert v.ok, v.bare_numbers
