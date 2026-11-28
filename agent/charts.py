"""查询结果 → Vega-Lite 规格。数据只从登记过的查询结果里取，模型不能自己编数据点。"""
from __future__ import annotations

from agent.db import QueryResult


def make_spec(r: QueryResult, kind: str, x: str, y: str, series: str | None = None) -> dict:
    for col in [x, y] + ([series] if series else []):
        if col not in r.columns:
            raise ValueError(f"{r.query_id} 里没有列 {col}，可用列：{', '.join(r.columns)}")
    if kind == "table":
        return {"type": "table", "query_id": r.query_id, "columns": r.columns, "rows": r.rows}
    if kind not in ("bar", "line"):
        raise ValueError("kind 只能是 bar、line 或 table")
    values = [dict(zip(r.columns, row)) for row in r.rows]
    x_is_time = bool(values) and isinstance(values[0][x], str) and values[0][x][:4].isdigit() and "-" in values[0][x]
    enc = {
        "x": {"field": x, "type": "temporal" if x_is_time else "nominal",
              **({} if x_is_time or kind == "line" else {"sort": "-y"})},
        "y": {"field": y, "type": "quantitative"},
    }
    if series:
        enc["color"] = {"field": series, "type": "nominal"}
    return {"$schema": "https://vega.github.io/schema/vega-lite/v5.json",
            "description": f"from {r.query_id}", "data": {"values": values},
            "mark": {"type": kind, "point": kind == "line"}, "encoding": enc}
