"""Postgres + pgvector 后端（可选）：子块向量存 Postgres，父块文本同表存一份。

为什么需要它——面试常问的索引问题，答案都在这张表的设计里：

- B-tree（Postgres 默认索引）：给结构化字段（source、parent_id）做精确查找和
  过滤，例如“只在退货政策这篇文档里找”。B-tree 是有序树，点查 / 范围查 O(log n)。
- HNSW（pgvector 的向量索引）：给 embedding 做近似最近邻。向量没有全序，
  B-tree 排不了序；HNSW 是分层小世界图，查的时候从顶层贪心往下走，
  O(log n) 级别找到近似最近的 k 个，代价是结果近似（recall < 100%），
  用 ef_search 调精度 / 速度的 trade-off。这是向量检索和传统索引的根本区别。
- IVFFlat 是另一条路线（先聚类、再在最近的几个簇里暴力算），建索引快、
  内存省，但召回通常不如 HNSW；数据量不大、要精度时选 HNSW。

这个模块不 import psycopg 就能用：建表 / 查库的 SQL 都是纯字符串函数，
可测试；真正连库时才在 connect() 里 import psycopg（requirements 里是可选依赖）。
没有 Postgres 也能跑完整测试：默认检索仍是内存 DuckDB + BM25。
"""
from __future__ import annotations

from dataclasses import dataclass

DEFAULT_TABLE = "doc_chunks"
DEFAULT_DIM = 1024  # BAAI/bge-m3 的向量维度；换模型要跟着改


def schema_sql(table: str = DEFAULT_TABLE, dim: int = DEFAULT_DIM) -> str:
    """建表 SQL：一个子块一行，向量列 + 父块文本冗余存一份（查到子块就能直接拿父块）。"""
    return f"""CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS {table} (
    child_id   TEXT PRIMARY KEY,
    parent_id  TEXT NOT NULL,
    source     TEXT NOT NULL,
    kind       TEXT NOT NULL DEFAULT 'doc',
    child_text TEXT NOT NULL,
    parent_text TEXT NOT NULL,
    embedding  VECTOR({dim}) NOT NULL
);
CREATE INDEX IF NOT EXISTS {table}_source_idx ON {table} USING btree (source);
CREATE INDEX IF NOT EXISTS {table}_embedding_idx ON {table}
    USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);
"""


def search_sql(table: str = DEFAULT_TABLE, dim: int = DEFAULT_DIM) -> str:
    """向量检索 SQL：<=> 是 pgvector 的余弦距离（越小越像），先按距离排，再取 k 个。
    k 不写进 SQL，用 $2 参数传，避免字符串拼接。

    注意：这里只返回子块 + 父块文本，不在 SQL 里做父块去重——
    同一父块的多个子块都命中时，去重是检索层的事（见 Retriever.search_docs），
    SQL 只负责把最像的 k 个子块拿回来。
    """
    return (f"SELECT child_id, parent_id, source, child_text, parent_text, "
            f"embedding <=> $1::vector({dim}) AS distance FROM {table} "
            f"ORDER BY distance ASC LIMIT $2;")


def upsert_sql(table: str = DEFAULT_TABLE, dim: int = DEFAULT_DIM) -> str:
    return (f"INSERT INTO {table} (child_id, parent_id, source, kind, child_text, parent_text, embedding) "
            f"VALUES ($1, $2, $3, $4, $5, $6, $7::vector({dim})) "
            f"ON CONFLICT (child_id) DO UPDATE SET "
            f"child_text = EXCLUDED.child_text, parent_text = EXCLUDED.parent_text, "
            f"embedding = EXCLUDED.embedding;")


@dataclass
class PgHit:
    child_id: str
    parent_id: str
    source: str
    child_text: str
    parent_text: str
    distance: float


class PgVectorStore:
    """薄薄一层封装：SQL 在上面三个函数里，这里只负责传参和收结果。

    conn 是 duck-typed：只要有 execute(sql, params) / fetchall() / commit() 就行，
    这样测试可以用假连接，不用真的起 Postgres。
    """

    def __init__(self, conn, table: str = DEFAULT_TABLE, dim: int = DEFAULT_DIM):
        self.conn = conn
        self.table = table
        self.dim = dim

    @classmethod
    def connect(cls, dsn: str, table: str = DEFAULT_TABLE, dim: int = DEFAULT_DIM) -> "PgVectorStore":
        import psycopg  # 懒 import：没装 psycopg 也能 import 这个模块、跑其它测试
        return cls(psycopg.connect(dsn), table, dim)

    def ensure_schema(self) -> None:
        self.conn.execute(schema_sql(self.table, self.dim))
        self.conn.commit()

    def upsert(self, child_id: str, parent_id: str, source: str, child_text: str,
               parent_text: str, embedding: list[float], kind: str = "doc") -> None:
        self.conn.execute(upsert_sql(self.table, self.dim),
                          [child_id, parent_id, source, kind, child_text, parent_text, embedding])
        self.conn.commit()

    def search(self, query_embedding: list[float], k: int = 5) -> list[PgHit]:
        cur = self.conn.execute(search_sql(self.table, self.dim), [query_embedding, k])
        rows = cur.fetchall() if hasattr(cur, "fetchall") else self.conn.fetchall()
        return [PgHit(*r) for r in rows]
