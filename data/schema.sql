-- 原始表：字段名保持 Shopify Admin API 的叫法。created_at 一律存 UTC。
CREATE TABLE products (
    product_id BIGINT, variant_id BIGINT, title VARCHAR, variant_title VARCHAR,
    product_type VARCHAR, vendor VARCHAR, sku VARCHAR,
    price DECIMAL(10,2), cost DECIMAL(10,2), status VARCHAR      -- active | archived
);
CREATE TABLE customers (
    customer_id BIGINT, created_at TIMESTAMP, country_code VARCHAR,
    accepts_marketing BOOLEAN, email_hash VARCHAR
);
CREATE TABLE orders (
    order_id BIGINT, checkout_id VARCHAR, created_at TIMESTAMP, customer_id BIGINT,  -- customer_id 为空 = 游客下单
    currency VARCHAR, subtotal DECIMAL(10,2), total_discounts DECIMAL(10,2),
    shipping DECIMAL(10,2), total_price DECIMAL(10,2),
    financial_status VARCHAR, fulfillment_status VARCHAR, cancelled_at TIMESTAMP,
    source_name VARCHAR, country_code VARCHAR, tags VARCHAR, test BOOLEAN
);
CREATE TABLE order_lines (
    line_id BIGINT, order_id BIGINT, product_id BIGINT, variant_id BIGINT, sku VARCHAR,
    title VARCHAR, quantity INTEGER, unit_price DECIMAL(10,2), line_discount DECIMAL(10,2)
);
CREATE TABLE refunds (
    refund_id BIGINT, order_id BIGINT, line_id BIGINT, created_at TIMESTAMP,
    amount DECIMAL(10,2), reason VARCHAR                          -- 金额为订单币种
);
CREATE TABLE fx_rates (currency VARCHAR, rate_to_eur DOUBLE);

-- 马德里本地时间：2026-10-25 01:00 UTC 之前是夏令时 UTC+2，之后 UTC+1。
CREATE MACRO madrid(ts) AS
    CASE WHEN ts < TIMESTAMP '2026-10-25 01:00:00' THEN ts + INTERVAL 2 HOUR ELSE ts + INTERVAL 1 HOUR END;

-- 有效订单：去掉测试单、取消单、重复提交（同一 checkout_id 只保留最早的一张），金额换算成 EUR。
CREATE VIEW v_orders_clean AS
WITH ranked AS (
    SELECT o.*, row_number() OVER (PARTITION BY checkout_id ORDER BY created_at, order_id) AS rn
    FROM orders o
    WHERE NOT test AND cancelled_at IS NULL
)
SELECT r.order_id, r.customer_id, r.country_code, r.source_name, r.currency,
       madrid(r.created_at) AS created_at_local,
       CAST(madrid(r.created_at) AS DATE) AS order_date_local,
       f.rate_to_eur,
       ROUND(r.subtotal * f.rate_to_eur, 2) AS subtotal_eur,
       ROUND(r.total_discounts * f.rate_to_eur, 2) AS discounts_eur,
       ROUND(r.shipping * f.rate_to_eur, 2) AS shipping_eur,
       ROUND(r.total_price * f.rate_to_eur, 2) AS total_eur,
       r.financial_status, r.fulfillment_status
FROM ranked r JOIN fx_rates f USING (currency)
WHERE r.rn = 1;

-- 行级净额（EUR）：gross − 折扣 − 退款。只包含有效订单的行。
CREATE VIEW v_lines_net AS
SELECT l.line_id, l.order_id, o.customer_id, o.country_code, o.source_name,
       o.created_at_local, o.order_date_local,
       l.product_id, l.variant_id, l.sku, l.title, p.product_type, p.status AS product_status,
       l.quantity,
       (l.unit_price = 0) AS is_gift,
       ROUND(l.quantity * l.unit_price * o.rate_to_eur, 2) AS gross_eur,
       ROUND(l.line_discount * o.rate_to_eur, 2) AS discount_eur,
       ROUND(COALESCE(r.refunded, 0) * o.rate_to_eur, 2) AS refund_eur,
       ROUND((l.quantity * l.unit_price - l.line_discount - COALESCE(r.refunded, 0)) * o.rate_to_eur, 2) AS net_eur,
       ROUND(l.quantity * p.cost, 2) AS cost_eur
FROM order_lines l
JOIN v_orders_clean o USING (order_id)
LEFT JOIN products p USING (variant_id)
LEFT JOIN (SELECT line_id, SUM(amount) AS refunded FROM refunds GROUP BY line_id) r USING (line_id);
