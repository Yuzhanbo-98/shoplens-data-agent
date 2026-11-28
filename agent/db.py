"""DuckDB 只读访问 + 查询结果登记（q1、q2……），引用校验和画图都从登记表取值。"""
from __future__ import annotations

import datetime as dt
import decimal
import threading
from dataclasses import dataclass, field
from typing import Any

import duckdb

from agent import sql_guard


@dataclass
class QueryResult:
    query_id: str
    sql: str
    columns: list[str]
    rows: list[list[Any]]
    total_rows: int
    truncated: bool
    warnings: list[str] = field(default_factory=list)

    def preview(self, n: int = 30) -> dict:
        return {"query_id": self.query_id, "columns": self.columns, "rows": self.rows[:n],
                "total_rows": self.total_rows, "truncated": self.truncated or self.total_rows > n,
                "sanity_warnings": self.warnings}


def _plain(v: Any) -> Any:
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat()
    return v


class Database:
    def __init__(self, path: str, *, row_limit: int = 200, timeout_s: float = 10.0):
        self.con = duckdb.connect(path, read_only=True)
        self.row_limit = row_limit
        self.timeout_s = timeout_s
        self._lock = threading.Lock()

    def execute(self, sql: str, query_id: str) -> QueryResult:
        body = sql_guard.check(sql)
        timer = threading.Timer(self.timeout_s, self.con.interrupt)
        with self._lock:
            timer.start()
            try:
                cur = self.con.execute(f"SELECT * FROM ({body}) AS _q LIMIT {self.row_limit + 1}")
                columns = [d[0] for d in cur.description]
                rows = [[_plain(v) for v in r] for r in cur.fetchall()]
                total = len(rows)
                if total > self.row_limit:
                    total = self.con.execute(f"SELECT COUNT(*) FROM ({body}) AS _q").fetchone()[0]
            except duckdb.InterruptException as e:
                raise TimeoutError(f"查询超过 {self.timeout_s:.0f} 秒被中止。") from e
            finally:
                timer.cancel()
        return QueryResult(query_id=query_id, sql=body, columns=columns, rows=rows[: self.row_limit],
                           total_rows=total, truncated=total > self.row_limit)

    def scalar(self, sql: str) -> Any:
        with self._lock:
            return _plain(self.con.execute(sql).fetchone()[0])

    def describe(self, table: str, sample_rows: int = 3) -> dict:
        names = {r[0] for r in self.con.execute("SELECT table_name FROM information_schema.tables").fetchall()}
        if table not in names:
            raise ValueError(f"没有表 {table}。可用：{', '.join(sorted(names))}")
        with self._lock:
            cols = self.con.execute(
                "SELECT column_name, data_type FROM information_schema.columns "
                "WHERE table_name = ? ORDER BY ordinal_position", [table]).fetchall()
            n = self.con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            info = []
            for name, typ in cols:
                nulls = self.con.execute(f'SELECT COUNT(*) - COUNT("{name}") FROM "{table}"').fetchone()[0]
                item = {"name": name, "type": typ, "null_rate": round(nulls / n, 3) if n else 0}
                if typ == "VARCHAR":
                    distinct = self.con.execute(
                        f'SELECT "{name}", COUNT(*) FROM "{table}" GROUP BY 1 ORDER BY 2 DESC LIMIT 9').fetchall()
                    if len(distinct) <= 8:
                        item["values"] = [d[0] for d in distinct]
                info.append(item)
            sample = [[_plain(v) for v in r] for r in
                      self.con.execute(f'SELECT * FROM "{table}" LIMIT {int(sample_rows)}').fetchall()]
        return {"table": table, "rows": n, "columns": info, "sample": sample}

    def tables(self) -> list[dict]:
        with self._lock:
            rows = self.con.execute(
                "SELECT table_name, table_type FROM information_schema.tables ORDER BY table_type, table_name").fetchall()
            return [{"name": t, "kind": "view" if k == "VIEW" else "table",
                     "rows": self.con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]} for t, k in rows]
