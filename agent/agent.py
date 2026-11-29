"""ShopLens 的入口：把会话、工具和手写循环组装起来，支持多轮追问。"""
from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from agent.db import Database
from agent.memory import MemoryStore, extract_facts
from agent.prompts import SYSTEM_PROMPT
from agent.retrieval import Retriever, load_long_docs
from agent.sanity import SanityChecker
from agent.session import Session
from agent.skills import Skill, format_inventory, load_skills
from agent.stream_verify import StreamVerifier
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
    skills: bool = False     # 开启 Skills：系统提示只贴清单，模型调 load_skill 读全文
    memory: bool = False     # 开启长期记忆：每轮后抽事实、记摘要；提问前把相关记忆拼进系统提示


@dataclass
class DataAgent:
    llm: LLM
    session: Session
    max_steps: int = 12
    flags: Flags = field(default_factory=Flags)
    history: list[dict] = field(default_factory=list)
    skills: dict[str, Skill] = field(default_factory=dict)
    memory: MemoryStore | None = None

    def system_prompt_for(self, question: str) -> str:
        """系统提示 = 常驻提示 + Skill 清单（只列名字，不贴全文）+ 本轮相关的长期记忆。"""
        prompt = SYSTEM_PROMPT + format_inventory(self.skills)
        if self.memory is not None:
            prompt += self.memory.format_context(question)
        return prompt

    def _record_turn(self, question: str, res: loop.LoopResult) -> None:
        """轮次记账（只在开启 memory 时）：抽用户原话里的显式事实 + 记一句话摘要。"""
        if self.memory is None:
            return
        for fact in extract_facts(question):
            self.memory.remember(fact)
        summary = (res.payload.get("text") or "")[:200]
        self.memory.add_episode(question, res.status, summary)

    def ask(self, question: str) -> loop.LoopResult:
        self.session.new_turn(question)
        tools = [t for t in self.session.tools() if self.flags.retrieval or t.name != "retrieve_context"]
        res = loop.run(self.llm, self.system_prompt_for(question), tools, self.history,
                       question, max_steps=self.max_steps)
        self.history = res.history
        self._record_turn(question, res)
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
        """边跑边 yield loop 事件（tool_start / tool_end / llm_text / done），见 core/loop.py。

        实时校验：final_answer 的参数文本是流式来的，引用一完整就喂给 StreamVerifier，
        一发现语义问题就以 verify_warning 事件推出去——不用等整轮跑完、不用等
        final_answer 被退回，调用方（CLI / HTTP）能立刻看到。
        """
        self.session.new_turn(question)
        verifier = StreamVerifier(question)
        tools = [t for t in self.session.tools() if self.flags.retrieval or t.name != "retrieve_context"]
        async for event in loop.arun_stream(self.llm, self.system_prompt_for(question), tools, self.history,
                                            question, max_steps=self.max_steps,
                                            tool_timeout=tool_timeout):
            if event["type"] == "tool_arg_delta" and event.get("name") == "final_answer":
                for issue in verifier.feed(event["text"], self.session.results):
                    yield {"type": "verify_warning", "issue": issue}
            if event["type"] == "done":
                self.history = event["result"].history
                self._record_turn(question, event["result"])
            yield event


def build(cfg: Config | None = None, *, llm: LLM | None = None, flags: Flags | None = None,
          retriever: Retriever | None = None, memory: MemoryStore | None = None) -> DataAgent:
    cfg = cfg or Config.from_env()
    flags = flags or Flags()
    db = Database(cfg.db_path)
    if retriever is None:
        embedder = (OpenAICompatEmbedder(cfg.embed_base_url, cfg.embed_api_key, cfg.embed_model)
                    if cfg.embed_base_url else None)
        doc_parents = load_long_docs() if flags.long_docs else None
        retriever = Retriever(embedder=embedder, doc_parents=doc_parents)
    skills = load_skills() if flags.skills else {}
    if memory is None and flags.memory:
        memory = MemoryStore.load(cfg.memory_path)
    session = Session(db=db, retriever=retriever, sanity=SanityChecker(db) if flags.sanity else None,
                      verify_claims=flags.verify_claims, max_sql_errors=cfg.max_sql_retries,
                      max_rewrites=cfg.max_rewrites, long_docs=flags.long_docs, skills=skills or None)
    return DataAgent(llm=llm or make_llm(cfg), session=session, max_steps=cfg.max_steps,
                     flags=flags, skills=skills, memory=memory)
