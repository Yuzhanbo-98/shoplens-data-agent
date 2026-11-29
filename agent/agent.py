"""ShopLens 的入口：把会话、工具和手写循环组装起来，支持多轮追问。"""
from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from agent.db import Database
from agent.prompts import SYSTEM_PROMPT
from agent.retrieval import Retriever, load_long_docs
from agent.sanity import SanityChecker
from agent.session import Session
from core import loop
from core.config import Config
from core.llm import LLM, OpenAICompatEmbedder, make_llm


@dataclass
class Flags:
    """消融实验用：把某个设计关掉，看分数掉多少。"""
    retrieval: bool = True
    sanity: bool = True
    verify_claims: bool = True
    long_docs: bool = False  # 开启父子检索 + retrieve_long_doc 工具（默认关闭，不影响现有评测）


@dataclass
class DataAgent:
    llm: LLM
    session: Session
    max_steps: int = 12
    flags: Flags = field(default_factory=Flags)
    history: list[dict] = field(default_factory=list)

    def ask(self, question: str) -> loop.LoopResult:
        self.session.new_turn(question)
        tools = [t for t in self.session.tools() if self.flags.retrieval or t.name != "retrieve_context"]
        res = loop.run(self.llm, SYSTEM_PROMPT, tools, self.history, question, max_steps=self.max_steps)
        self.history = res.history
        return res

    async def aask(self, question: str, *, tool_timeout: float = 30.0) -> loop.LoopResult:
        """异步版 ask：模型调用不占事件循环，同批非终止工具并行跑、单个超时即取消。

        同步 ask() 原样保留，评测继续走它；新代码（CLI --stream、将来的 HTTP 服务）走这里。
        """
        res: loop.LoopResult | None = None
        async for event in self.ask_stream(question, tool_timeout=tool_timeout):
            if event["type"] == "done":
                res = event["result"]
        assert res is not None
        return res

    async def ask_stream(self, question: str, *, tool_timeout: float = 30.0) -> AsyncIterator[dict]:
        """边跑边 yield loop 事件（tool_start / tool_end / llm_text / done），见 core/loop.py。"""
        self.session.new_turn(question)
        tools = [t for t in self.session.tools() if self.flags.retrieval or t.name != "retrieve_context"]
        async for event in loop.arun_stream(self.llm, SYSTEM_PROMPT, tools, self.history,
                                            question, max_steps=self.max_steps,
                                            tool_timeout=tool_timeout):
            if event["type"] == "done":
                self.history = event["result"].history
            yield event


def build(cfg: Config | None = None, *, llm: LLM | None = None, flags: Flags | None = None,
          retriever: Retriever | None = None) -> DataAgent:
    cfg = cfg or Config.from_env()
    flags = flags or Flags()
    db = Database(cfg.db_path)
    if retriever is None:
        embedder = (OpenAICompatEmbedder(cfg.embed_base_url, cfg.embed_api_key, cfg.embed_model)
                    if cfg.embed_base_url else None)
        doc_parents = load_long_docs() if flags.long_docs else None
        retriever = Retriever(embedder=embedder, doc_parents=doc_parents)
    session = Session(db=db, retriever=retriever, sanity=SanityChecker(db) if flags.sanity else None,
                      verify_claims=flags.verify_claims, max_sql_errors=cfg.max_sql_retries,
                      max_rewrites=cfg.max_rewrites, long_docs=flags.long_docs)
    return DataAgent(llm=llm or make_llm(cfg), session=session, max_steps=cfg.max_steps, flags=flags)
