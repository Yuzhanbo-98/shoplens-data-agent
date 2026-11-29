"""RAG 检索：手写 BM25 + （可选）向量检索，用 RRF 融合。

知识库 = 指标 YAML（每个指标切两块：定义+同义词 / 排除项+注意点）+ 表说明 + 已验证的问题→SQL 例子。
例子带 uses（依赖的指标 / 表）：用户问法和某条例子像，就顺着 uses 把对应的口径定义也往前排。
这样例子越多，“说法千奇百怪但口径是同一个”的问题越容易找到正确定义。
向量存在内存 DuckDB 里，用 list_cosine_similarity 查，不引入向量数据库：五十多块用不着。
embedding 结果按（模型, 文本哈希）缓存到 knowledge/.embed_cache.json，评测可复现、不重复花钱。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import duckdb
import yaml

from agent.chunking import ParentChunk, chunk_document, flatten_children
from agent.pgvector_store import PgVectorStore  # noqa: F401  (可选后端：PG_DSN 配好后用它存子块向量)

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Chunk:
    id: str              # 块 id，例如 metric.net_sales#def
    source: str          # 来源条目 id，例如 metric.net_sales（评测 recall 按它算）
    kind: str            # metric | table | example
    text: str
    score: float = 0.0
    uses: tuple[str, ...] = ()   # 只有例子有：它依赖的指标 / 表 / 说明


class Embedder(Protocol):
    model: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def load_chunks(root: Path = ROOT) -> list[Chunk]:
    chunks: list[Chunk] = []
    for f in sorted((root / "metrics").glob("*.yaml")):
        m = yaml.safe_load(f.read_text(encoding="utf-8"))
        src = f"metric.{m['id']}"
        tables = tuple(f"table.{t}" for t in ("v_orders_clean", "v_lines_net") if t in m["sql"])
        chunks.append(Chunk(f"{src}#def", src, "metric",
                            f"指标 {m['id']}：{m['name']}。同义词：{', '.join(m.get('aliases', []))}。"
                            f"定义：{m['definition']} 单位：{m.get('unit', '')}。参考 SQL：\n{m['sql']}",
                            uses=tables))
        chunks.append(Chunk(f"{src}#notes", src, "metric",
                            f"指标 {m['id']}（{m['name']}）的排除项：{', '.join(m.get('excludes', []))}。"
                            f"注意：{m.get('notes', '')}"))
    for t in yaml.safe_load((root / "knowledge" / "tables.yaml").read_text(encoding="utf-8")):
        chunks.append(Chunk(t["id"], t["id"], "table", f"{t['name']}：{t['text']}"))
    for e in yaml.safe_load((root / "knowledge" / "examples.yaml").read_text(encoding="utf-8")):
        chunks.append(Chunk(e["id"], e["id"], "example", f"问题：{e['question']}\nSQL：\n{e['sql']}",
                            uses=tuple(e.get("uses", []))))
    return chunks


def load_long_docs(root: Path = ROOT) -> list[ParentChunk]:
    """把 knowledge/long_docs/ 下的长文档按父子切好。默认只在显式开启时调用，
    不进默认知识库——长文档进默认检索会挤占指标定义的名额。"""
    parents: list[ParentChunk] = []
    docs_dir = root / "knowledge" / "long_docs"
    if not docs_dir.exists():
        return parents
    for f in sorted(docs_dir.glob("*.md")):
        parents.extend(chunk_document(f"doc.{f.stem}", f.read_text(encoding="utf-8")))
    return parents


_CJK = re.compile(r"[一-鿿]+")
# 停用词：纯数字（日期里的 9、10、15 会和 SQL 里的日期乱匹配）、高频虚词。
_STOP = {"the", "of", "in", "for", "and", "a", "an", "by", "to", "what", "was", "were", "is", "how", "many", "much",
         "de", "la", "el", "en", "los", "las", "del", "y", "que", "qué", "cuál", "cuántos", "fue", "por"}
_STOP_ZH = set("的了是多少有个吗呢和在一每月日号年")


def _stem(t: str) -> str:
    """极简词干：去掉英文 / 西语复数和阴阳性词尾（orders→order，netos / netas→net），够 BM25 用。"""
    for suf in ("es", "s"):
        if len(t) > 4 and t.endswith(suf):
            t = t[: -len(suf)]
            break
    if len(t) > 3 and t[-1] in "oa":
        t = t[:-1]
    return t


def tokenize(text: str) -> list[str]:
    """拉丁词按词切；中文按单字 + 相邻双字（不用分词库，对“净销售额/销售额”这种已经够用）。"""
    text = text.lower()
    toks = [_stem(t) for t in re.findall(r"[a-záéíóúñü0-9_]+", text) if not t.isdigit() and t not in _STOP]
    for run in _CJK.findall(text):
        toks.extend(ch for ch in run if ch not in _STOP_ZH)
        toks.extend(run[i:i + 2] for i in range(len(run) - 1))
    return toks


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.tf = [Counter(d) for d in docs]
        self.len = [len(d) for d in docs]
        self.avg = sum(self.len) / max(len(docs), 1)
        df = Counter(t for d in docs for t in set(d))
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query: list[str]) -> list[float]:
        out = []
        for tf, dl in zip(self.tf, self.len):
            s = 0.0
            for t in query:
                if t in tf:
                    f = tf[t]
                    s += self.idf[t] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / self.avg))
            out.append(s)
        return out


class Retriever:
    def __init__(self, chunks: list[Chunk] | None = None, embedder: Embedder | None = None,
                 cache_path: Path = ROOT / "knowledge" / ".embed_cache.json",
                 doc_parents: list[ParentChunk] | None = None):
        self.chunks = chunks if chunks is not None else load_chunks()
        self.bm25 = BM25([tokenize(c.text) for c in self.chunks])
        self.embedder = embedder
        self.cache_path = cache_path
        self.max_examples = 2
        self.link_weight = 0.5
        self.metric_link_weight = 0.3
        self._by_source: dict[str, list[int]] = {}
        for i, c in enumerate(self.chunks):
            if c.kind != "example":
                self._by_source.setdefault(c.source, []).append(i)
        self.vec = None
        if embedder is not None:
            self._index_vectors()
        # 父子检索（长文档）：子块打分、父块返回。默认不加载，长文档走独立方法 search_docs。
        self.doc_parents = doc_parents or []
        self._doc_children = flatten_children(self.doc_parents)
        self._doc_parent_by_id = {p.id: p for p in self.doc_parents}
        self._doc_bm25 = BM25([tokenize(c.text) for c in self._doc_children]) if self._doc_children else None

    def search_docs(self, query: str, k: int = 3) -> list[Chunk]:
        """长文档检索：子块 BM25 召回 → 按父块去重 → 返回整段父块文本。

        返回的是父块（kind="doc"），不是子块：模型拿到的是包含例外条款的完整段落，
        而不是只提到关键词的一句话。score 是该父块最好那个子块的 BM25 分数。
        """
        if self._doc_bm25 is None:
            return []
        scores = self._doc_bm25.scores(tokenize(query))
        best: dict[str, float] = {}
        for child, s in zip(self._doc_children, scores):
            if s > 0:
                best[child.parent_id] = max(best.get(child.parent_id, 0.0), s)
        ranked = sorted(best, key=lambda pid: -best[pid])[:k]
        return [Chunk(pid, self._doc_parent_by_id[pid].source, "doc",
                      self._doc_parent_by_id[pid].text, round(best[pid], 4)) for pid in ranked]

    # ---------- 向量部分 ----------
    def _embed_cached(self, texts: list[str]) -> list[list[float]]:
        cache = json.loads(self.cache_path.read_text()) if self.cache_path.exists() else {}
        key = lambda t: hashlib.sha1(f"{self.embedder.model}\n{t}".encode()).hexdigest()
        todo = [t for t in texts if key(t) not in cache]
        for i in range(0, len(todo), 32):
            batch = todo[i:i + 32]
            for t, v in zip(batch, self.embedder.embed(batch)):
                cache[key(t)] = v
        if todo:
            self.cache_path.write_text(json.dumps(cache))
        return [cache[key(t)] for t in texts]

    def _index_vectors(self) -> None:
        vecs = self._embed_cached([c.text for c in self.chunks])
        self.vec = duckdb.connect(":memory:")
        self.vec.execute("CREATE TABLE emb (i INTEGER, v DOUBLE[])")
        self.vec.executemany("INSERT INTO emb VALUES (?, ?)", list(enumerate(vecs)))

    def _vector_rank(self, query: str) -> list[int]:
        q = self._embed_cached([query])[0]
        rows = self.vec.execute(
            "SELECT i FROM emb ORDER BY list_cosine_similarity(v, ?::DOUBLE[]) DESC", [q]).fetchall()
        return [r[0] for r in rows]

    # ---------- 检索 ----------
    def search(self, query: str, k: int = 5, kinds: list[str] | None = None,
               mode: str = "hybrid") -> list[Chunk]:
        allowed = [i for i, c in enumerate(self.chunks) if not kinds or c.kind in kinds]
        allowed_set = set(allowed)
        bm = self.bm25.scores(tokenize(query))
        top = max(bm) or 1.0
        score = {i: bm[i] / top for i in allowed if bm[i] > 0}
        # 例子 → 口径的链接：定义块额外加上“链接到它的最像那条例子”的分数 × LINK_WEIGHT
        # 指标 → 它查的视图也一样（权重更低）：问“净销售额”时把 v_lines_net 的说明一起带上
        # 同一个定义块被多条链接时只取最大的那份加分，避免“被链接次数多”压过真正的字面匹配
        boost: dict[int, float] = {}
        for e, c in enumerate(self.chunks):
            if c.uses and bm[e] > 0:
                w = self.link_weight if c.kind == "example" else self.metric_link_weight
                for src in c.uses:
                    for j in self._by_source.get(src, []):
                        if j in allowed_set:
                            boost[j] = max(boost.get(j, 0.0), w * bm[e] / top)
        for j, add in boost.items():
            score[j] = score.get(j, 0.0) + add
        lex_rank = sorted(score, key=lambda i: -score[i])
        if mode == "bm25" or self.vec is None:
            ranked = [(i, score[i]) for i in lex_rank]
        else:
            vrank = [i for i in self._vector_rank(query) if i in allowed_set]
            fused: dict[int, float] = {}
            for rank_list in (lex_rank, vrank):          # RRF：1 / (60 + 名次)
                for r, i in enumerate(rank_list):
                    fused[i] = fused.get(i, 0) + 1 / (60 + r + 1)
            ranked = sorted(fused.items(), key=lambda x: -x[1])
        hits = [Chunk(self.chunks[i].id, self.chunks[i].source, self.chunks[i].kind, self.chunks[i].text, round(s, 4))
                 for i, s in ranked]
        if kinds:
            return hits[:k]
        # 不限类型时按类型配额返回：定义类（指标 / 表 / 说明）占前面的位置，SQL 例子最多 n_ex 条放后面。
        # 不这样做的话，例子越多，越容易把“口径定义”挤出前几名，模型看到 SQL 却看不到口径。
        n_ex = min(self.max_examples, k // 2)
        # 配额按“来源条目”算：同一个指标的定义块和注意事项块一起给，只占一个名额
        srcs: list[str] = []
        for h in hits:
            if h.kind != "example" and h.source not in srcs and len(srcs) < k - n_ex:
                srcs.append(h.source)
        defs = [h for h in hits if h.kind != "example" and h.source in srcs]
        exs = [h for h in hits if h.kind == "example"][: k - len(srcs)]
        return defs + exs


def top_sources(chunks: list[Chunk], k: int = 3) -> list[str]:
    """按名次去重后的前 k 个来源条目，评测 recall@k 用。"""
    out: list[str] = []
    for c in chunks:
        if c.source not in out:
            out.append(c.source)
    return out[:k]
