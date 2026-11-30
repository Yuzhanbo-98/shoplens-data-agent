"""长期记忆：三层 + 冲突规则。

三层（对应面试问的“用户状态 / 核心状态 / 跨会话上下文 / 长期记忆”）：
- 工作记忆：当前这轮的 history（DataAgent.history），轮次结束即失效，不持久化。
- 情景记忆（episodic）：每轮一句话摘要（问了什么、什么状态、结论要点），
  存在本地 JSON 里，上限 50 条，满了丢最旧的。用来回答“上次我们查了什么”。
- 语义记忆（semantic）：从用户明确说的话里抽出来的事实 / 偏好 / 规则，
  长期保留，跨会话生效。只存用户明确表达的，不存模型推断的——
  推断的偏好写进长期记忆是记忆污染的主要来源。

冲突规则（用户说法和记忆打架时谁赢）：
1. 用户最新一次明确纠正 > 旧记忆（新事实 supersedes 旧事实，旧的保留但标记 superseded，不删除——可审计）。
2. 显式说法 > 推断：本模块只抽显式说法，所以规则 2 在这里是结构保证，不是运行时判断。
3. 冲突时不悄悄覆盖：如果新说法和旧记忆在同一 topic 上但内容不同，记下 supersedes 链；
   模型在回答时看到新旧两条，应以新的为准，并在必要时向用户确认，而不是二选一后假装旧的没存在过。

抽取是规则式的（中文显式表达），不是 LLM 抽取：可预测、可测试、不花 token。
覆盖的说法就三种，之外的用户原话不进长期记忆——宁可漏记，不要错记。
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from agent.retrieval import tokenize

MAX_EPISODES = 50

# （正则，kind）——topic 的取法见 extract_facts。
# rule 的 topic 是粗粒度的“框”（按·算 / 规则·用）：同一框里一次只有一条生效的规则，
# 新规则 supersedes 旧规则。preference 的 topic 是对象本身（不同偏好可以共存）。
# correction 不自己定 topic：remember() 时按 token 重叠找到它纠正的那条旧事实，继承其 topic。
_PATTERNS = [
    (re.compile(r"以后都?按(?P<val>.+?)(?P<verb>来|算|统计|回答|办)"), "rule"),
    (re.compile(r"以后(都)?用(?P<val>.+?)\s*[。！？.!?]?$"), "rule"),
    (re.compile(r"我喜欢(?P<topic>.+?)\s*[。！？.!?]?$"), "preference"),
    (re.compile(r"我偏好(?P<topic>.+?)\s*[。！？.!?]?$"), "preference"),
    (re.compile(r"(不对|错了|纠正一下)[：:，, ]*(?P<topic>.+?)\s*[。！？.!?]?$"), "correction"),
    (re.compile(r"记住[：:，, ]*我(?P<topic>.+?)\s*[。！？.!?]?$"), "preference"),
]


@dataclass
class Fact:
    id: str
    topic: str
    text: str
    kind: str                      # rule | preference | correction
    status: str = "active"         # active | superseded
    supersedes: str = ""           # 被它取代的旧事实 id
    created_at: float = field(default_factory=time.time)


@dataclass
class Episode:
    question: str
    status: str
    summary: str
    created_at: float = field(default_factory=time.time)


def extract_facts(text: str) -> list[Fact]:
    """从一句用户原话里抽事实。只认上面 6 种显式说法，其余返回 []。"""
    out: list[Fact] = []
    s = text.strip()
    for pat, kind in _PATTERNS:
        m = pat.search(s)
        if not m:
            continue
        if kind == "rule" and "verb" in m.groupdict() and m.group("verb"):
            topic = f"口径·{m.group('verb')}"
        elif kind == "rule":
            topic = "规则·用"
        else:
            topic = m.group("topic").strip()
        if not topic or len(topic) > 40:
            continue
        out.append(Fact(id="", topic=topic, text=s, kind=kind))
        break  # 一句话只抽一条，避免同一句话反复进记忆
    return out


class MemoryStore:
    def __init__(self, facts: list[Fact] | None = None, episodes: list[Episode] | None = None,
                 path: Path | None = None):
        self.facts = facts or []
        self.episodes = episodes or []
        self.path = path
        self._n = len(self.facts)

    # ---------- 语义记忆 ----------
    def remember(self, fact: Fact) -> Fact:
        """存入一条事实；冲突时旧的标记 superseded（保留可审计，不删除）。
        - rule / preference：同一 topic 的新事实取代旧的。
        - correction：按 token 重叠找到它纠正的那条旧事实（最近的一条），取代它并继承其 topic；
          找不到可纠正的旧事实时，按自己的 topic 存。"""
        fact.id = fact.id or f"f{self._n + 1}"
        self._n += 1
        target: Fact | None = None
        if fact.kind == "correction":
            qt = set(tokenize(fact.text))
            for old in reversed(self.facts):
                if old.status == "active" and len(qt & set(tokenize(old.topic + " " + old.text))) >= 2:
                    target = old
                    break
            if target is not None:
                fact.topic = target.topic
        else:
            for old in self.facts:
                if old.status == "active" and old.topic == fact.topic and old.text != fact.text:
                    target = old
                    break
        if target is not None:
            target.status = "superseded"
            fact.supersedes = target.id
        self.facts.append(fact)
        self.save()
        return fact

    def active_facts(self) -> list[Fact]:
        return [f for f in self.facts if f.status == "active"]

    def recall(self, query: str, k: int = 3) -> list[Fact]:
        """按 token 重叠给 active 事实打分，返回最相关的 k 条。无重叠返回 []，不硬凑。"""
        qt = set(tokenize(query))
        if not qt:
            return []
        scored = []
        for f in self.active_facts():
            overlap = len(qt & set(tokenize(f.topic + " " + f.text)))
            if overlap:
                scored.append((overlap, f))
        scored.sort(key=lambda x: -x[0])
        return [f for _, f in scored[:k]]

    def format_context(self, query: str, k: int = 3) -> str:
        """拼进系统提示的记忆段。明确告诉模型：记忆可能过时，用户最新说法为准。"""
        hits = self.recall(query, k)
        if not hits:
            return ""
        lines = ["\n长期记忆（用户以前明确说过的；可能已过时——如果和用户这次的说法冲突，以这次的为准）："]
        lines += [f"- [{f.kind}] {f.text}" for f in hits]
        return "\n".join(lines)

    # ---------- 情景记忆 ----------
    def add_episode(self, question: str, status: str, summary: str) -> None:
        self.episodes.append(Episode(question, status, summary))
        if len(self.episodes) > MAX_EPISODES:
            self.episodes = self.episodes[-MAX_EPISODES:]
        self.save()

    # ---------- 持久化 ----------
    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"facts": [asdict(f) for f in self.facts],
                                         "episodes": [asdict(e) for e in self.episodes]},
                                        ensure_ascii=False, indent=1), encoding="utf-8")

    @classmethod
    def load(cls, path: Path | str) -> "MemoryStore":
        path = Path(path)
        if not path.exists():
            return cls(path=path)
        data = json.loads(path.read_text(encoding="utf-8"))
        facts = [Fact(**f) for f in data.get("facts", [])]
        store = cls(facts, [Episode(**e) for e in data.get("episodes", [])], path)
        store._n = len(facts)
        return store
