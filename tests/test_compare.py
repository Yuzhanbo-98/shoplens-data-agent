from evals.compare import results_match


def test_order_and_names_ignored_with_tolerance():
    assert results_match([("ES", 1052), ("MX", 329)], [["mx", 329], ["es", 1052.0]])
    assert results_match([(79810.23,)], [[79810.0, "extra"]])


def test_rate_as_percent_and_zero_rows():
    assert results_match([(0.015,)], [[1.5]])
    assert results_match([("Dress", 10.0)], [["Dress", 10.0], ["Gift Tote Bag", 0.0]])


def test_mismatch():
    assert not results_match([(785,)], [[1983]])
    assert not results_match([(1,), (2,)], [[1]])


def test_top_n_prefix_and_zero_value_rows():
    gold_sql = "SELECT title, SUM(q) FROM t GROUP BY 1 ORDER BY 2 DESC LIMIT 1"
    assert results_match([("Dress", 490)], [["Dress", 490], ["Shoes", 390]], gold_sql)
    assert not results_match([("Dress", 490)], [["Shoes", 390], ["Dress", 490]], gold_sql)
    assert results_match([("Dress", 10.0, 3)], [["Dress", 10.0, 3], ["Gift", 0.0, 5]])


def test_month_key_as_date_or_string():
    import datetime as dt
    gold = [(dt.date(2026, 9, 1), 592), (dt.date(2026, 10, 1), 805)]
    agent = [["2026-09", 592], ["2026-10", 805]]
    assert results_match(gold, agent)
    assert not results_match(gold, [["2026-09", 805], ["2026-10", 592]])
