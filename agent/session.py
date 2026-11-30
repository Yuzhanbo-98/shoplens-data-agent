"""一次对话的状态：查询登记表、计数器、多轮记忆。工具都绑定在这个对象上。"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from agent import charts, claims, stream_verify
from agent.db import Database, QueryResult
from agent.retrieval import Chunk, Retriever
from agent.sanity import SanityChecker
from agent.skills import Skill
from agent.sql_guard import UnsafeSQL
from core.loop import Tool, ToolResult, dumps


@dataclass
class Session:
    db: Database
    retriever: Retriever
    sanity: SanityChecker | None
    verify_claims: bool = True
    max_sql_errors: int = 3
    max_rewrites: int = 2
    long_docs: bool = False  # 开启后才注册 retrieve_long_doc 工具；默认关闭，不影响现有评测
    skills: dict[str, Skill] | None = None  # 有 Skills 时才注册 load_skill 工具
    results: dict[str, QueryResult] = field(default_factory=dict)
    retrievals: list[list[Chunk]] = field(default_factory=list)
    charts: dict[str, dict] = field(default_factory=dict)
    question: str = ""
    sql_errors: int = 0
    rewrites: int = 0

    def new_turn(self, question: str) -> None:
        """多轮：查询登记表跨轮保留（追问可以引用上一轮的 q 编号），计数器每轮重置。"""
        self.question = question
        self.sql_errors = 0
        self.rewrites = 0

    # ---------------- 工具实现 ----------------
    def retrieve_context(self, query: str, k: int = 5, kinds: list[str] | None = None) -> ToolResult:
        hits = self.retriever.search(query, k=min(int(k), 10), kinds=kinds)
        self.retrievals.append(hits)
        return ToolResult(dumps([{"id": c.source, "kind": c.kind, "text": c.text} for c in hits]))

    def retrieve_long_doc(self, query: str, k: int = 3) -> ToolResult:
        """长文档检索：子块召回、父块返回。问政策、口径说明这类长文档问题时用它，
        别用 retrieve_context——后者只对短的指标/表/例子块有效。"""
        hits = self.retriever.search_docs(query, k=min(int(k), 5))
        self.retrievals.append(hits)
        return ToolResult(dumps([{"id": c.id, "kind": c.kind, "text": c.text} for c in hits]))

    def load_skill(self, name: str) -> ToolResult:
        """按需加载一个 Skill 的全文。模型先在系统提示里看到 Skill 清单，
        判断相关再调这个工具读全文——全文不常驻上下文。"""
        skill = (self.skills or {}).get(name)
        if skill is None:
            available = ", ".join((self.skills or {})) or "无"
            return ToolResult(f"没有这个 Skill：{name}。可用的 Skill：{available}。")
        tools = "、".join(skill.allowed_tools) if skill.allowed_tools else "通用工具"
        return ToolResult(f"# Skill：{skill.name}\n\n{skill.description}\n\n"
                          f"只能用这些工具：{tools}。\n\n{skill.body}")

    def list_tables(self) -> ToolResult:
        return ToolResult(dumps(self.db.tables()))

    def describe_table(self, table: str, sample_rows: int = 3) -> ToolResult:
        return ToolResult(dumps(self.db.describe(table, min(int(sample_rows), 5))))

    def run_sql(self, sql: str, purpose: str = "") -> ToolResult:
        if self.sql_errors >= self.max_sql_errors:
            return ToolResult(f"SQL 已连续失败 {self.sql_errors} 次，不要再试。请用 final_answer 如实说明没能完成，"
                              "以及最后一次的报错。")
        qid = f"q{len(self.results) + 1}"
        try:
            r = self.db.execute(sql, qid)
        except (UnsafeSQL, TimeoutError) as e:
            self.sql_errors += 1
            return ToolResult(f"拒绝执行：{e}")
        except Exception as e:  # DuckDB 报错原文交还给模型自己改
            self.sql_errors += 1
            return ToolResult(f"SQL 报错（第 {self.sql_errors}/{self.max_sql_errors} 次）：{e}")
        self.sql_errors = 0
        if self.sanity is not None:
            r.warnings = self.sanity.check(r)
        self.results[qid] = r
        return ToolResult(dumps(r.preview()))

    def make_chart(self, query_id: str, kind: str, x: str, y: str, series: str | None = None) -> ToolResult:
        r = self.results.get(query_id)
        if r is None:
            return ToolResult(f"没有查询 {query_id}。")
        spec = charts.make_spec(r, kind, x, y, series)
        cid = f"c{len(self.charts) + 1}"
        self.charts[cid] = spec
        return ToolResult(dumps({"chart_id": cid, "kind": kind, "points": len(r.rows)}))

    def ask_clarification(self, question: str, options: list[str]) -> ToolResult:
        return ToolResult("已把问题交给用户。", terminal=True,
                          payload={"status": "clarify", "text": question, "options": options})

    def final_answer(self, text: str, metric_ids: list[str] | None = None,
                     chart_ids: list[str] | None = None) -> ToolResult:
        v = claims.verify(text, self.results, self.question)
        # 实时校验的第二道：数字对了还不够，描述的语义也得对上（留出集 X07 那类问题）。
        sem = stream_verify.check_text(text, self.results, self.question) if self.verify_claims else []
        ok = v.ok and not sem
        payload = {"status": "answered", "raw": text, "text": v.rendered, "metric_ids": metric_ids or [],
                   "charts": {c: self.charts[c] for c in (chart_ids or []) if c in self.charts},
                   "verdict": {"ok": ok, "refs": v.n_refs, "bare_numbers": v.bare_numbers,
                               "missing": v.missing, "fabrication_rate": v.fabrication_rate,
                               "semantic_issues": sem}}
        if not self.verify_claims or ok:
            return ToolResult("已交付。", terminal=True, payload=payload)
        if self.rewrites >= self.max_rewrites:
            # 两次重写仍不通过：不交付有问题的数字
            payload.update(status="gave_up", text="没能给出每个数字都有来源的结论，因此不给出数字。")
            return ToolResult("已停止。", terminal=True, payload=payload)
        self.rewrites += 1
        feedback = v.feedback() if not v.ok else "结论没有通过引用校验。"
        if sem:
            feedback += "引用和描述对不上：" + "；".join(i["detail"] for i in sem) + "请核对引用的行和列再重写。"
        return ToolResult(feedback + f"（第 {self.rewrites}/{self.max_rewrites} 次退回）")

    # ---------------- 工具定义 ----------------
    def tools(self) -> list[Tool]:
        s = {"type": "string"}
        tools = [
            Tool("retrieve_context", "检索知识库：指标定义与口径、表/视图说明、已验证的问题→SQL 例子。写 SQL 前先调用。",
                 {"type": "object", "properties": {
                     "query": s, "k": {"type": "integer", "default": 5},
                     "kinds": {"type": "array", "items": {"enum": ["metric", "table", "example"]}}},
                  "required": ["query"]}, self.retrieve_context),
            Tool("list_tables", "列出所有表和视图及行数。", {"type": "object", "properties": {}}, self.list_tables),
            Tool("describe_table", "查看一张表的列、类型、空值率、枚举值和示例行。",
                 {"type": "object", "properties": {"table": s, "sample_rows": {"type": "integer", "default": 3}},
                  "required": ["table"]}, self.describe_table),
            Tool("run_sql", "只读执行一条 DuckDB SELECT。返回 query_id（q1、q2…）、列、行和 sanity_warnings。",
                 {"type": "object", "properties": {"sql": s, "purpose": s}, "required": ["sql"]}, self.run_sql),
            Tool("make_chart", "用已有查询结果画图（bar / line / table）。",
                 {"type": "object", "properties": {
                     "query_id": s, "kind": {"enum": ["bar", "line", "table"]}, "x": s, "y": s, "series": s},
                  "required": ["query_id", "kind", "x", "y"]}, self.make_chart),
            Tool("ask_clarification", "问题含糊时向用户提问并结束本轮。",
                 {"type": "object", "properties": {"question": s, "options": {"type": "array", "items": s}},
                  "required": ["question", "options"]}, self.ask_clarification),
            Tool("final_answer", "交付结论。统计数字必须写成 {{cell:qN.rM.列名}} 引用。",
                 {"type": "object", "properties": {
                     "text": s, "metric_ids": {"type": "array", "items": s},
                     "chart_ids": {"type": "array", "items": s}}, "required": ["text"]}, self.final_answer),
        ]
        if self.long_docs:
            tools.insert(1, Tool(
                "retrieve_long_doc",
                "检索长文档（店铺政策、数据口径说明）：子块召回、父块返回整段。问退货、测试订单、币种、时区这类政策问题时用它，不用 retrieve_context。",
                {"type": "object", "properties": {"query": s, "k": {"type": "integer", "default": 3}},
                 "required": ["query"]}, self.retrieve_long_doc))
        if self.skills:
            tools.insert(1, Tool(
                "load_skill",
                "按需加载一个 Skill 的全文（触发条件、工作流、禁区）。先看系统提示里的 Skill 清单，相关才调；一次只读一个。",
                {"type": "object", "properties": {"name": s}, "required": ["name"]},
                self.load_skill))
        return tools
