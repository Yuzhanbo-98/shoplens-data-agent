"""反编造：结论里的数字必须写成单元格引用，渲染时由程序从查询结果取值。

引用语法： {{cell:q2.r0.net_sales_eur}}          原样输出
           {{cell:q2.r0.refund_rate|pct}}         比例 × 100，保留 1 位，加 %
           {{cell:q1.r3.orders|int}}              整数，千分位

verify() 找出三类问题：引用不存在、引用了被截断看不到的行、以及“裸数字”（没有引用的数字）。
允许的裸数字：日期（2026-10-01、10 月、15 日、11/1）、年份、问题里出现过的数字、窗口长度（90 天）、
以及某次查询返回的行数（“共 6 个商品”可以由结果行数直接核对）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from agent.db import QueryResult

REF = re.compile(r"\{\{\s*cell:(q\d+)\.r(\d+)\.([^\s|}]+)(?:\|(pct|int|eur))?\s*\}\}")
NUM = re.compile(r"(?<![\w.])[-+]?\d[\d,]*(?:\.\d+)?(?:%|(?![A-Za-z\d]))")   # 30L、6mm 这类商品名里的数字不算
TRIVIAL = {"0", "100"}   # “净额为 0”“已乘 100”这类常数不算编造

DATE_LIKE = [
    re.compile(r"\d{1,2}(?:\s*[–\-~]\s*\d{1,2})?\s*(?:de\s+)?(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre)\b", re.I),   # 1–7 November、1 de noviembre
    re.compile(r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre)\.?\s*\d{1,2}(?!\d)(?:\s*[–\-~]\s*\d{1,2}(?!\d))?", re.I),      # Nov 1–7（不吃 October 2026 的 20）
    re.compile(r"\b\d{1,2}/\d{1,2}\b"),                  # 11/1、9/30
    re.compile(r"\d{1,2}(?:\s*[–\-~至到、,，和]\s*\d{1,2})+\s*(?=月|日|号)"),   # 9–11 月、9、10、11 月
    re.compile(r"\b\d{4}-\d{2}-\d{2}\b"),
    re.compile(r"\d{1,4}\s*(?:年|月|日|号|周|天|days?|weeks?|días?|semanas?)", re.I),
    re.compile(r"\b(?:19|20)\d{2}\b"),
    re.compile(r"\b(?:Q[1-4]|top\s*\d+|前\s*\d+)\b", re.I),
    re.compile(r"^\s*\d{1,2}[.)、]\s", re.M),          # 列表序号 “1. ” “2) ”
]


@dataclass
class Verdict:
    ok: bool
    rendered: str
    missing: list[str] = field(default_factory=list)
    misformatted: list[str] = field(default_factory=list)
    bare_numbers: list[str] = field(default_factory=list)
    n_refs: int = 0

    @property
    def fabrication_rate(self) -> float:
        total = self.n_refs + len(self.bare_numbers)
        return len(self.bare_numbers) / total if total else 0.0

    def feedback(self) -> str:
        parts = []
        if self.misformatted:
            parts.append("这些引用用错了 |pct（列里的值已经是百分数，再乘 100 会出错，去掉 |pct）：" + "，".join(self.misformatted))
        if self.missing:
            parts.append("这些引用找不到对应单元格：" + "，".join(self.missing))
        if self.bare_numbers:
            parts.append("这些数字没有引用来源：" + "，".join(self.bare_numbers) +
                         "。请改成 {{cell:qN.rM.列名}}；如果是派生数字（差值、增长率），先用 SQL 算出来再引用。")
        return "结论没有通过引用校验。" + " ".join(parts)


def fmt(value: Any, style: str | None) -> str:
    if value is None:
        return "（空）"
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return str(value)
    if style == "pct":
        return f"{value * 100:.1f}%"
    if style == "int" or (isinstance(value, int) and style is None):
        return f"{int(round(value)):,}"
    return f"{value:,.2f}"


def _numbers_in(text: str) -> set[str]:
    return {m.group(0).rstrip("%").replace(",", "") for m in NUM.finditer(text)}


def verify(text: str, results: dict[str, QueryResult], question: str = "") -> Verdict:
    missing: list[str] = []
    misformatted: list[str] = []
    n_refs = 0

    def sub(m: re.Match) -> str:
        nonlocal n_refs
        qid, row, col, style = m.group(1), int(m.group(2)), m.group(3), m.group(4)
        r = results.get(qid)
        if r is None or col not in r.columns or row >= len(r.rows):
            missing.append(m.group(0))
            return "⟦?⟧"
        value = r.rows[row][r.columns.index(col)]
        if style == "pct" and isinstance(value, (int, float)) and abs(value) > 1.5:
            misformatted.append(m.group(0))
            return "⟦?⟧"
        n_refs += 1
        return "⟦" + fmt(value, style) + "⟧"

    marked = REF.sub(sub, text)
    # 去掉已引用的值和允许的“非统计数字”，剩下的就是裸数字
    scan = re.sub(r"⟦[^⟧]*⟧", " ", marked)
    for pat in DATE_LIKE:
        scan = pat.sub(" ", scan)
    allowed = _numbers_in(question) | {str(r.total_rows) for r in results.values()} | TRIVIAL
    bare = [n.group(0) for n in NUM.finditer(scan)
            if n.group(0).rstrip("%").replace(",", "") not in allowed]
    rendered = marked.replace("⟦", "").replace("⟧", "")
    return Verdict(ok=not missing and not bare and not misformatted, rendered=rendered, missing=missing,
                   misformatted=misformatted, bare_numbers=bare, n_refs=n_refs)
