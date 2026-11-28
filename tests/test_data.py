def test_dirty_data_traps_exist(db):
    q = db.scalar
    assert q("SELECT COUNT(*) FROM orders WHERE test") > 0
    assert q("SELECT COUNT(*) FROM orders WHERE cancelled_at IS NOT NULL") > 0
    assert q("SELECT COUNT(*) - COUNT(DISTINCT checkout_id) FROM orders") > 0
    assert q("SELECT COUNT(*) FROM orders WHERE customer_id IS NULL") > 0
    assert q("SELECT COUNT(DISTINCT currency) FROM orders") == 3
    assert q("SELECT COUNT(*) FROM order_lines WHERE unit_price = 0") > 0
    assert q("SELECT COUNT(*) FROM products WHERE status = 'archived'") > 0
    assert q("SELECT COUNT(*) FROM refunds r JOIN order_lines l USING (line_id) "
             "WHERE r.amount < l.quantity * l.unit_price - l.line_discount - 0.01") > 0   # 部分退款
    # 跨天：UTC 日期与马德里日期不同的订单
    assert q("SELECT COUNT(*) FROM v_orders_clean v JOIN orders o USING (order_id) "
             "WHERE CAST(o.created_at AS DATE) <> v.order_date_local") > 0


def test_clean_view_removes_dirty_orders(db):
    q = db.scalar
    assert q("SELECT COUNT(*) FROM v_orders_clean") < q("SELECT COUNT(*) FROM orders")
    assert q("SELECT COUNT(*) FROM v_orders_clean v JOIN orders o USING (order_id) WHERE o.test") == 0


def test_generation_is_deterministic(tmp_path, db):
    from agent.db import Database
    from data.generate import build
    p = tmp_path / "again.duckdb"
    build(p)
    assert Database(str(p)).scalar("SELECT SUM(net_eur) FROM v_lines_net") == db.scalar("SELECT SUM(net_eur) FROM v_lines_net")
