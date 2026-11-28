from agent.sanity import SanityChecker


def warn(db, sql):
    r = db.execute(sql, "q1")
    return " ".join(SanityChecker(db).check(r))


def test_row_explosion(db):
    w = warn(db, "SELECT SUM(o.total_price) FROM orders o JOIN order_lines l USING (order_id) WHERE NOT o.test")
    assert "行爆炸" in w


def test_raw_table_without_test_filter_or_fx(db):
    w = warn(db, "SELECT SUM(total_price) FROM orders")
    assert "测试单" in w and "换汇" in w


def test_empty_and_out_of_window(db):
    w = warn(db, "SELECT COUNT(*) AS n FROM v_orders_clean WHERE order_date_local = DATE '2025-01-01' AND 1=0")
    assert "结果为空" not in w   # COUNT 返回一行 0，不算空
    w = warn(db, "SELECT * FROM v_orders_clean WHERE order_date_local = '2025-01-01'")
    assert "结果为空" in w and "数据窗口" in w


def test_rate_out_of_range(db):
    w = warn(db, "SELECT 15.0 AS refund_rate")
    assert "比例" in w


def test_clean_query_has_no_warnings(db):
    assert warn(db, "SELECT ROUND(SUM(net_eur), 2) AS net FROM v_lines_net") == ""
