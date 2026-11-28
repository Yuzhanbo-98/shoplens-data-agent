"""ShopLens 的入口：把会话、工具和手写循环组装起来，支持多轮追问。"""
from __future__ import annotations

from dataclasses import dataclass, field

from agent.db import Database
from agent.prompts import SYSTEM_PROMPT
from agent.retrieval import Retriever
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


def build(cfg: Config | None = None, *, llm: LLM | None = None, flags: Flags | None = None,
          retriever: Retriever | None = None) -> DataAgent:
    cfg = cfg or Config.from_env()
    flags = flags or Flags()
    db = Database(cfg.db_path)
    if retriever is None:
        embedder = (OpenAICompatEmbedder(cfg.embed_base_url, cfg.embed_api_key, cfg.embed_model)
                    if cfg.embed_base_url else None)
        retriever = Retriever(embedder=embedder)
    session = Session(db=db, retriever=retriever, sanity=SanityChecker(db) if flags.sanity else None,
                      verify_claims=flags.verify_claims, max_sql_errors=cfg.max_sql_retries,
                      max_rewrites=cfg.max_rewrites)
    return DataAgent(llm=llm or make_llm(cfg), session=session, max_steps=cfg.max_steps, flags=flags)
