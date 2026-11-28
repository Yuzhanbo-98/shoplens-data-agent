"""L2 比对：Agent 的查询结果是否和 gold SQL 的结果一致。

忽略行序和列名，数值相对容差 0.5%（或绝对 0.01）；比例允许 0.15 与 15（%）两种写法；
全零行和含零值的多余行忽略（例如“每个商品类型”里多出来的赠品类）；
gold 是“前 N 名”时，Agent 返回更长的排序列表也算对，只比前 N 行。Agent 可以多返回列，但 gold 的每一列都要能找到对应列。
"""
from __future__ import annotations

import datetime as dt
import decimal
import re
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


def _month_keys(col: list) -> list:
    """一整列都是月初日期（2026-09-01）时，统一成 '2026-09'，和 strftime('%Y-%m') 的写法对齐。"""
    if col and all(isinstance(x, str) and re.fullmatch(r"\d{4}-\d{2}(-01)?", x) for x in col):
        return [x[:7] for x in col]
    return col


def _col_eq(a: list, b: list) -> bool:
    a, b = _month_keys(a), _month_keys(b)
    if all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in a + b):
        return all(_num_eq(x, y) for x, y in zip(sorted(a), sorted(b)))
    return sorted(map(str, a)) == sorted(map(str, b))


def _drop_zero_rows(rows: list[list]) -> list[list]:
    def zero(r):
        nums = [v for v in r if isinstance(v, (int, float)) and not isinstance(v, bool)]
        return bool(nums) and all(v == 0 for v in nums)
    return [r for r in rows if not zero(r)]


def _has_zero(r: list) -> bool:
    return any(v == 0 or v is None for v in r if not isinstance(v, (str, bool)))


def results_match(gold_rows: list[tuple], agent_rows: list[list], gold_sql: str = "") -> bool:
    g = _drop_zero_rows([[_norm(v) for v in r] for r in gold_rows])
    a = _drop_zero_rows([[_norm(v) for v in r] for r in agent_rows])
    if not g:
        return False
    if _match(g, a):
        return True
    # 零值行（例如净额为 0 的赠品类）不算错
    a_nz = [r for r in a if not _has_zero(r)]
    if a_nz != a and _match(g, a_nz):
        return True
    # gold 是“前 N 名”（ORDER BY ... LIMIT N），Agent 返回了更长的排序列表：比前 N 行
    if re.search(r"order\s+by.+limit\s+\d+", gold_sql, re.I | re.S) and len(a) > len(g):
        return _match(g, a[: len(g)])
    return False


def _match(g: list[list], a: list[list]) -> bool:
    if len(g) != len(a) or not g:
        return False
    a_cols = [list(c) for c in zip(*a)]
    used: set[int] = set()
    used_order: list[int] = []
    for gc in zip(*g):
        hit = next((j for j, ac in enumerate(a_cols) if j not in used and _col_eq(list(gc), ac)), None)
        if hit is None:
            return False
        used_order.append(hit)
        used.add(hit)
    # 列各自对上之后，再按行核对一遍，防止“列里的值都对、但配错了行”
    order = list(used_order)
    return _rows_eq(g, [[r[j] for j in order] for r in a])


def _cell_eq(x: Any, y: Any) -> bool:
    if isinstance(x, (int, float)) and isinstance(y, (int, float)) and not isinstance(x, bool):
        return _num_eq(y, x)
    return str(_month_keys([x])[0]) == str(_month_keys([y])[0])


def _rows_eq(g: list[list], a: list[list]) -> bool:
    left = list(a)
    for gr in g:
        hit = next((k for k, ar in enumerate(left) if all(_cell_eq(x, y) for x, y in zip(gr, ar))), None)
        if hit is None:
            return False
        left.pop(hit)
    return True
