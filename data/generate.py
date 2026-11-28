"""在本地生成 ShopLens 的 DuckDB 数据库（确定性，seed=42）。

表结构照搬 Shopify Admin API；商品来自 lumi-es-test 开发店（data/shopify_products.json，
可用 export_shopify.py 重新导出），订单、客户、退款在本地模拟，并故意埋入脏数据：

  测试单 test=true · 重复提交（同一 checkout_id 两张单）· 部分退款 · 零元赠品行
  · 少量 USD/GBP 订单 · UTC 与马德里跨天 · 游客下单（customer_id 为空）· 一个已归档商品 · 取消单

用法：python -m data.generate            # 生成 data/shop.duckdb
"""
from __future__ import annotations

import hashlib
import json
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

import duckdb

HERE = Path(__file__).resolve().parent
START = datetime(2026, 9, 1)        # 数据窗口：2026-09-01 至 2026-11-15（“今天”冻结在 11-15）
END = datetime(2026, 11, 15, 22, 59)    # UTC；马德里是 UTC+1，所以本地日期不超过 11-15
FX = {"EUR": 1.0, "USD": 0.92, "GBP": 1.17}
GIFT_SKU = "GIFT-TOTE"


def load_products() -> list[dict]:
    """每个变体一行。优先读导出的真实商品；没有就用内置的 lumi-es-test 商品列表。"""
    path = HERE / "shopify_products.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    base = [  # (title, type, price, cost_ratio, variants)
        ("Linen Midi Dress", "Dress", 49.90, 0.38, ["S / Beige", "M / Beige", "L / Beige", "M / Sage Green", "XL / Sage Green"]),
        ("CloudStep Running Shoes", "Shoes", 59.00, 0.45, ["EU 38 / White", "EU 39 / White", "EU 40 / White", "EU 42 / Black", "EU 43 / Black"]),
        ("Mulberry Silk Scarf", "Accessories", 35.00, 0.30, ["Blue Floral", "Red Geometric"]),
        ("Non-slip Yoga Mat 6mm", "Sport", 29.90, 0.35, ["Purple", "Black"]),
        ("Waterproof Travel Backpack 30L", "Bags", 45.00, 0.40, ["Grey", "Navy"]),
        # 陷阱：已归档商品，9 月还在卖，之后下架
        ("Bamboo Sunglasses", "Accessories", 24.00, 0.25, ["Tortoise"]),
        # 陷阱：零元赠品（满 80 欧送），会拉低“平均单价”
        ("Gift Tote Bag", "Gift", 0.00, 0.0, ["Default"]),
    ]
    rows, pid = [], 1001
    for title, ptype, price, ratio, variants in base:
        for i, v in enumerate(variants, 1):
            sku = GIFT_SKU if ptype == "Gift" else f"p{pid}-v{i}"
            rows.append({"product_id": pid, "variant_id": pid * 100 + i, "title": title, "variant_title": v,
                         "product_type": ptype, "vendor": "Lumi Home & Style", "sku": sku,
                         "price": price, "cost": round(price * ratio, 2) if price else 1.20,
                         "status": "archived" if title == "Bamboo Sunglasses" else "active"})
        pid += 1
    return rows


def build(db_path: Path, seed: int = 42) -> dict[str, int]:
    rng = random.Random(seed)
    products = load_products()
    sellable = [p for p in products if p["product_type"] != "Gift"]
    gift = next(p for p in products if p["product_type"] == "Gift")
    weights = {"Dress": 5, "Shoes": 4, "Accessories": 3, "Sport": 3, "Bags": 2}

    countries = ["ES"] * 55 + ["MX"] * 18 + ["CO"] * 7 + ["AR"] * 5 + ["CL"] * 5 + ["US"] * 6 + ["GB"] * 4
    currency_of = {"US": "USD", "GB": "GBP"}

    customers = []
    for cid in range(1, 3001):
        created = START - timedelta(days=rng.randint(0, 200)) if rng.random() < 0.3 else \
            START + timedelta(days=rng.randint(0, 70), hours=rng.randint(0, 23))
        customers.append({"customer_id": 50000 + cid, "created_at": created, "country_code": rng.choice(countries),
                          "accepts_marketing": rng.random() < 0.4,
                          "email_hash": hashlib.sha1(f"c{cid}".encode()).hexdigest()[:16]})
    # 3000 个注册客户里约 1,200 个在窗口内下过单；前 100 个是“忠实客户”，下单概率是普通客户的 4 倍
    cust_weights = [4 if i < 100 else 1 for i in range(len(customers))]

    orders, lines, refunds = [], [], []
    oid, lid, rid = 100001, 1, 1
    n_orders = 1950
    span = (END - START).total_seconds()
    for k in range(n_orders):
        # 订单量随时间缓慢增长；11 月初有促销
        t = START + timedelta(seconds=span * (rng.random() ** 0.85))
        if rng.random() < 0.05:
            t = datetime(2026, 11, 1) + timedelta(hours=rng.uniform(-3, 4))   # 跨天陷阱：UTC 10-31 晚上 = 马德里 11-01
        guest = rng.random() < 0.12
        cust = None if guest else rng.choices(customers, weights=cust_weights)[0]
        country = cust["country_code"] if cust else rng.choice(countries)
        currency = currency_of.get(country, "EUR")
        source = rng.choices(["web", "instagram", "tiktok", "google"], weights=[55, 20, 15, 10])[0]

        n_lines = rng.choices([1, 2, 3], weights=[45, 40, 15])[0]
        order_lines, subtotal, discounts = [], 0.0, 0.0
        for _ in range(n_lines):
            pool = [p for p in sellable if p["status"] == "active" or t < datetime(2026, 10, 1)]
            p = rng.choices(pool, weights=[weights.get(x["product_type"], 1) for x in pool])[0]
            qty = rng.choices([1, 2, 3], weights=[80, 16, 4])[0]
            price = round(p["price"] / FX[currency], 2) if currency != "EUR" else p["price"]
            disc = round(qty * price * 0.10, 2) if source == "instagram" and rng.random() < 0.5 else 0.0
            order_lines.append({"line_id": lid, "order_id": oid, "product_id": p["product_id"],
                                "variant_id": p["variant_id"], "sku": p["sku"], "title": p["title"],
                                "quantity": qty, "unit_price": price, "line_discount": disc})
            subtotal += qty * price
            discounts += disc
            lid += 1
        if subtotal >= 80 / FX[currency]:
            order_lines.append({"line_id": lid, "order_id": oid, "product_id": gift["product_id"],
                                "variant_id": gift["variant_id"], "sku": GIFT_SKU, "title": gift["title"],
                                "quantity": 1, "unit_price": 0.0, "line_discount": 0.0})
            lid += 1
        shipping = 0.0 if subtotal >= 60 / FX[currency] else round(4.95 / FX[currency], 2)
        total = round(subtotal - discounts + shipping, 2)

        cancelled = t + timedelta(hours=rng.randint(1, 30)) if rng.random() < 0.03 else None
        is_test = rng.random() < 0.012
        fin = "paid"
        # 退款：约 6% 的订单退 1 行，其中一半是部分退款
        if not cancelled and not is_test and rng.random() < 0.06:
            target = rng.choice([l for l in order_lines if l["unit_price"] > 0])
            full = target["quantity"] * target["unit_price"] - target["line_discount"]
            amount = round(full if rng.random() < 0.5 else full * rng.choice([0.3, 0.5]), 2)
            refunds.append({"refund_id": rid, "order_id": oid, "line_id": target["line_id"],
                            "created_at": min(t + timedelta(days=rng.randint(3, 20)), END), "amount": amount,
                            "reason": rng.choice(["size", "damaged", "changed_mind", "late_delivery"])})
            rid += 1
            fin = "partially_refunded"
        if cancelled:
            fin = "voided"
        order = {"order_id": oid, "checkout_id": f"chk_{oid}", "created_at": t,
                 "customer_id": cust["customer_id"] if cust else None, "currency": currency,
                 "subtotal": round(subtotal, 2), "total_discounts": round(discounts, 2), "shipping": shipping,
                 "total_price": total, "financial_status": fin,
                 "fulfillment_status": "fulfilled" if t < END - timedelta(days=3) else "unfulfilled",
                 "cancelled_at": cancelled, "source_name": source, "country_code": country,
                 "tags": "test" if is_test else "", "test": is_test}
        orders.append(order)
        lines.extend(order_lines)
        oid += 1

        # 陷阱：约 1.5% 的订单被重复提交（同一 checkout_id，晚几十秒，金额完全相同）
        if rng.random() < 0.015 and not is_test:
            dup = dict(order, order_id=oid, created_at=t + timedelta(seconds=rng.randint(5, 90)))
            orders.append(dup)
            for l in order_lines:
                lines.append(dict(l, line_id=lid, order_id=oid))
                lid += 1
            oid += 1

    # 注册时间不能晚于第一次下单
    first = {}
    for o in orders:
        if o["customer_id"] is not None:
            first[o["customer_id"]] = min(first.get(o["customer_id"], o["created_at"]), o["created_at"])
    for c in customers:
        if c["customer_id"] in first and c["created_at"] > first[c["customer_id"]]:
            c["created_at"] = first[c["customer_id"]] - timedelta(minutes=rng.randint(2, 600))

    db_path.unlink(missing_ok=True)
    con = duckdb.connect(str(db_path))
    con.execute((HERE / "schema.sql").read_text(encoding="utf-8"))
    _insert(con, "products", products)
    _insert(con, "customers", customers)
    _insert(con, "orders", orders)
    _insert(con, "order_lines", lines)
    _insert(con, "refunds", refunds)
    _insert(con, "fx_rates", [{"currency": c, "rate_to_eur": r} for c, r in FX.items()])
    counts = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
              for t in ["products", "customers", "orders", "order_lines", "refunds", "v_orders_clean"]}
    con.close()
    return counts


def _insert(con, table: str, rows: list[dict]) -> None:
    cols = list(rows[0].keys())
    con.executemany(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                    [[r[c] for c in cols] for r in rows])


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "shop.duckdb"
    print(build(out))
