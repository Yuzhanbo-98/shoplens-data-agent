"""合理性检查：每次 run_sql 之后自动运行。只发警告，不改结果；警告随结果交还给模型。

覆盖：空结果 · 全空列 · join 后对订单级金额求和（行爆炸）· 数量级超过全店总额
· 比例/百分比越界 · 日期超出数据窗口 · 直接查原始表却没处理测试单/币种。
"""
from __future__ import annotations

import re

from agent.db import Database, QueryResult

DATA_START, DATA_END = "2026-09-01", "2026-11-15"
ORDER_LEVEL = ("total_price", "subtotal", "shipping", "total_discounts", "total_eur", "subtotal_eur",
               "shipping_eur", "discounts_eur")


class SanityChecker:
    def __init__(self, db: Database):
        # 全店所有订单（含脏数据）按欧元算的总额，用作“不可能更大”的上限
        self.ceiling = db.scalar(
            "SELECT SUM(o.total_price * f.rate_to_eur) FROM orders o JOIN fx_rates f USING (currency)") or 0

    def check(self, r: QueryResult) -> list[str]:
        w: list[str] = []
        sql = r.sql.lower()
        if r.total_rows == 0:
            w.append("结果为空：检查过滤条件、日期范围（数据只有 2026-09-01 至 2026-11-15）和取值拼写。")
        for i, col in enumerate(r.columns):
            vals = [row[i] for row in r.rows]
            if vals and all(v is None for v in vals):
                w.append(f"列 {col} 全部为空（NULL），可能是 join 没对上或除以了 0。")
        line_level = "order_lines" in sql or "v_lines_net" in sql
        if " join " in f" {sql} " and line_level:
            for c in ORDER_LEVEL:
                if re.search(rf"sum\s*\(\s*[\w.]*\b{c}\b", sql):
                    w.append(f"可能的行爆炸：对订单级金额 {c} 求和，同时 join 了行级表，"
                             "一张订单有几行就会被算几遍。行级金额请用 v_lines_net.net_eur / gross_eur。")
                    break
        for i, col in enumerate(r.columns):
            nums = [row[i] for row in r.rows if isinstance(row[i], (int, float)) and not isinstance(row[i], bool)]
            if not nums:
                continue
            name = col.lower()
            if self.ceiling and max(abs(x) for x in nums) > self.ceiling * 1.05 and \
                    not any(k in name for k in ("id", "count", "qty", "quantity", "orders")):
                w.append(f"数量级异常：{col} 的值超过了全店所有订单的总额（约 {self.ceiling:,.0f} 欧），"
                         "多半是重复计算。")
            if any(k in name for k in ("pct", "percent", "百分")) and max(nums) > 100:
                w.append(f"{col} 看起来是百分比，但有值超过 100。")
            elif any(k in name for k in ("rate", "ratio", "share", "margin", "率")) and \
                    (max(nums) > 1 or min(nums) < -1):
                w.append(f"{col} 看起来是比例（0–1），但有值超出范围，确认是不是已经乘过 100 或分母错了。")
        for d in re.findall(r"'(\d{4}-\d{2}-\d{2})'", r.sql):
            if d < "2026-08-01" or d > "2026-12-31":
                w.append(f"日期 {d} 远离数据窗口 {DATA_START} 至 {DATA_END}，确认时间理解是否正确。")
                break
        raw = re.search(r"\bfrom\s+(orders|order_lines)\b|\bjoin\s+(orders|order_lines)\b", sql)
        if raw and "v_orders_clean" not in sql and "v_lines_net" not in sql:
            if "test" not in sql:
                w.append("直接查了原始表 orders/order_lines，但没有排除测试单（test）、取消单和重复提交；"
                         "除非问题就是关于这些数据，否则请用 v_orders_clean / v_lines_net。")
            if re.search(r"sum\s*\(", sql) and "rate_to_eur" not in sql and "currency" not in sql:
                w.append("对原始金额求和但没有换汇：orders 里有 USD/GBP 订单。")
        return w
