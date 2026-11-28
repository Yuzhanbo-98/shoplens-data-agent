"""RAG 检索：手写 BM25 + （可选）向量检索，用 RRF 融合。

知识库 = 指标 YAML（每个指标切两块：定义+同义词 / 排除项+注意点）+ 表说明 + 已验证的问题→SQL 例子。
向量存在内存 DuckDB 里，用 list_cosine_similarity 查，不引入向量数据库：约 70 块用不着。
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

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Chunk:
    id: str              # 块 id，例如 metric.net_sales#def
    source: str          # 来源条目 id，例如 metric.net_sales（评测 recall 按它算）
    kind: str            # metric | table | example
    text: str
    score: float = 0.0


class Embedder(Protocol):
    model: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def load_chunks(root: Path = ROOT) -> list[Chunk]:
    chunks: list[Chunk] = []
    for f in sorted((root / "metrics").glob("*.yaml")):
        m = yaml.safe_load(f.read_text(encoding="utf-8"))
        src = f"metric.{m['id']}"
        chunks.append(Chunk(f"{src}#def", src, "metric",
                            f"指标 {m['id']}：{m['name']}。同义词：{', '.join(m.get('aliases', []))}。"
                            f"定义：{m['definition']} 单位：{m.get('unit', '')}。参考 SQL：\n{m['sql']}"))
        chunks.append(Chunk(f"{src}#notes", src, "metric",
                            f"指标 {m['id']}（{m['name']}）的排除项：{', '.join(m.get('excludes', []))}。"
                            f"注意：{m.get('notes', '')}"))
    for t in yaml.safe_load((root / "knowledge" / "tables.yaml").read_text(encoding="utf-8")):
        chunks.append(Chunk(t["id"], t["id"], "table", f"{t['name']}：{t['text']}"))
    for e in yaml.safe_load((root / "knowledge" / "examples.yaml").read_text(encoding="utf-8")):
        chunks.append(Chunk(e["id"], e["id"], "example", f"问题：{e['question']}\nSQL：\n{e['sql']}"))
    return chunks


_CJK = re.compile(r"[一-鿿]+")


def tokenize(text: str) -> list[str]:
    """拉丁词按词切；中文按单字 + 相邻双字（不用分词库，对“净销售额/销售额”这种已经够用）。"""
    text = text.lower()
    toks = re.findall(r"[a-záéíóúñü0-9_]+", text)
    for run in _CJK.findall(text):
        toks.extend(run)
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
                 cache_path: Path = ROOT / "knowledge" / ".embed_cache.json"):
        self.chunks = chunks if chunks is not None else load_chunks()
        self.bm25 = BM25([tokenize(c.text) for c in self.chunks])
        self.embedder = embedder
        self.cache_path = cache_path
        self.vec = None
        if embedder is not None:
            self._index_vectors()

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
        bm = self.bm25.scores(tokenize(query))
        bm_rank = sorted(allowed, key=lambda i: -bm[i])
        if mode == "bm25" or self.vec is None:
            ranked = [(i, bm[i]) for i in bm_rank if bm[i] > 0]
        else:
            vrank = [i for i in self._vector_rank(query) if i in set(allowed)]
            fused: dict[int, float] = {}
            for rank_list in (bm_rank, vrank):          # RRF：1 / (60 + 名次)
                for r, i in enumerate(rank_list):
                    fused[i] = fused.get(i, 0) + 1 / (60 + r + 1)
            ranked = sorted(fused.items(), key=lambda x: -x[1])
        out, seen = [], set()
        for i, s in ranked:
            c = self.chunks[i]
            if c.id in seen:
                continue
            seen.add(c.id)
            out.append(Chunk(c.id, c.source, c.kind, c.text, round(s, 4)))
            if len(out) >= k:
                break
        return out


def top_sources(chunks: list[Chunk], k: int = 3) -> list[str]:
    """按名次去重后的前 k 个来源条目，评测 recall@k 用。"""
    out: list[str] = []
    for c in chunks:
        if c.source not in out:
            out.append(c.source)
    return out[:k]
