"""L2 比对：Agent 的查询结果是否和 gold SQL 的结果一致。

忽略行序和列名，数值相对容差 0.5%（或绝对 0.01）；比例允许 0.15 与 15（%）两种写法；
全零行忽略（例如“每个商品”里多出来的零元赠品行）。Agent 可以多返回列，但 gold 的每一列都要能找到对应列。
"""
from __future__ import annotations

import datetime as dt
import decimal
from typing import Any

TOL = 0.005


def _norm(v: Any) -> Any:
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat()[:10]
    if isinstance(v, str):
        s = v.strip()
        return s[:10] if len(s) >= 10 and s[:4].isdigit() and s[4] == "-" else s.lower()
    return v


def _num_eq(a: float, b: float) -> bool:
    for x in (a, a / 100, a * 100):
        if abs(x - b) <= max(0.01, abs(b) * TOL):
            return True
    return False


def _col_eq(a: list, b: list) -> bool:
    if all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in a + b):
        return all(_num_eq(x, y) for x, y in zip(sorted(a), sorted(b)))
    return sorted(map(str, a)) == sorted(map(str, b))


def _drop_zero_rows(rows: list[list]) -> list[list]:
    def zero(r):
        nums = [v for v in r if isinstance(v, (int, float)) and not isinstance(v, bool)]
        return bool(nums) and all(v == 0 for v in nums)
    return [r for r in rows if not zero(r)]


def results_match(gold_rows: list[tuple], agent_rows: list[list]) -> bool:
    g = _drop_zero_rows([[_norm(v) for v in r] for r in gold_rows])
    a = _drop_zero_rows([[_norm(v) for v in r] for r in agent_rows])
    if len(g) != len(a) or not g:
        return False
    a_cols = [list(c) for c in zip(*a)]
    used: set[int] = set()
    for gc in zip(*g):
        hit = next((j for j, ac in enumerate(a_cols) if j not in used and _col_eq(list(gc), ac)), None)
        if hit is None:
            return False
        used.add(hit)
    return True
