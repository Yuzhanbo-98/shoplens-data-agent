"""父子分块 + pgvector 后端的测试：都不需要真的起 Postgres。"""
from agent.chunking import ChildChunk, ParentChunk, chunk_document, flatten_children, split_children, split_parents
from agent.pgvector_store import PgVectorStore, schema_sql, search_sql, upsert_sql
from agent.retrieval import Retriever, load_long_docs
from tests.fakes import ScriptedLLM

LONG = ("顾客自签收之日起 30 天内可以申请退货。退货商品必须保持全新未使用、吊牌完整。"
        "以下商品不接受退货：定制刻字商品、内衣类商品、以及明确标注最终销售的清仓商品。"
        "礼品行商品不参与退款金额计算，退货时赠品需要一并寄回。"
        "退款在仓库确认收货后的 3 到 5 个工作日内原路退回。部分退款只退商品金额，不退运费。"
        "退款完成后，退款金额不计入净销售额，退款率按退款订单数除以总订单数计算。")


def test_parent_child_sizes_and_ids():
    parents = chunk_document("doc.test", LONG * 6, parent_chars=800, child_chars=200)
    assert len(parents) >= 2
    assert all(p.id.startswith("doc.test#p") for p in parents)
    assert all(len(p.text) <= 850 for p in parents)  # 单句超长时允许略超，不拦腰切断
    children = flatten_children(parents)
    assert children and all(c.parent_id in {p.id for p in parents} for c in children)
    assert all(len(c.text) <= 250 for c in children)
    # 父块之间有重叠：相邻父块共享至少一句话的文本
    assert any(s in parents[1].text for s in parents[0].text.split("。") if len(s) > 10)


def test_short_and_empty_documents():
    assert chunk_document("doc.x", "") == []
    one = chunk_document("doc.x", "一句话。")
    assert len(one) == 1 and len(one[0].children) == 1
    assert one[0].children[0].text == "一句话。"


def test_split_children_covers_parent_text():
    parent = split_parents(LONG * 3, parent_chars=800)[0]
    kids = split_children(parent, child_chars=200)
    assert len(kids) >= 2
    assert kids[0].startswith(parent[:20])


def test_search_docs_returns_parent_not_child_snippet():
    from agent.retrieval import Chunk
    # 两篇父块：第一篇讲退货天数，第二篇讲定制商品不退；问定制商品，应返回第二篇整段
    p1 = ParentChunk("doc.a#p1", "doc.a", "doc", "退货期限是 30 天。商品必须全新未使用。",
                     [ChildChunk("doc.a#p1c1", "doc.a#p1", "doc.a", "退货期限是 30 天。")])
    p2 = ParentChunk("doc.a#p2", "doc.a", "doc", "定制刻字商品不接受退货。清仓商品不接受退货。",
                     [ChildChunk("doc.a#p2c1", "doc.a#p2", "doc.a", "定制刻字商品不接受退货。")])
    r = Retriever(chunks=[Chunk("x", "x", "metric", "占位")], doc_parents=[p1, p2])
    hits = r.search_docs("定制商品能退吗", k=2)
    assert hits and hits[0].id == "doc.a#p2"
    assert "清仓商品" in hits[0].text  # 返回的是整段父块，不是只提到定制的那一句
    assert r.search_docs("无关问题 xyz", k=2) == []


def test_long_doc_file_is_chunked_and_searchable():
    parents = load_long_docs()
    assert parents, "knowledge/long_docs/store_policies.md 应被切成父块"
    r = Retriever(doc_parents=parents)
    hits = r.search_docs("定制商品可以退货吗", k=2)
    assert hits and "定制刻字商品" in hits[0].text
    hits = r.search_docs("测试订单算进销售额吗", k=2)
    assert hits and "测试订单" in hits[0].text


def test_pgvector_sql_uses_hnsw_and_cosine_distance():
    schema = schema_sql(dim=1024)
    assert "CREATE EXTENSION IF NOT EXISTS vector" in schema
    assert "VECTOR(1024)" in schema
    assert "USING hnsw (embedding vector_cosine_ops)" in schema
    assert "USING btree (source)" in schema  # 结构化过滤走 B-tree，不是向量索引
    assert "m = 16" in schema and "ef_construction = 64" in schema
    sql = search_sql(dim=1024)
    assert "embedding <=> $1::vector(1024)" in sql
    assert "ORDER BY distance ASC LIMIT $2" in sql
    assert "ON CONFLICT (child_id) DO UPDATE" in upsert_sql()


def test_pgvector_store_uses_fake_connection():
    class FakeConn:
        def __init__(self):
            self.calls = []
            self.rows = [("doc.a#p1c1", "doc.a#p1", "doc.a", "子块", "父块全文", 0.12)]

        def execute(self, sql, params=None):
            self.calls.append((sql, params))
            return self

        def fetchall(self):
            return self.rows

        def commit(self):
            self.calls.append(("commit", None))

    store = PgVectorStore(FakeConn())
    store.ensure_schema()
    store.upsert("doc.a#p1c1", "doc.a#p1", "doc.a", "子块", "父块全文", [0.1, 0.2])
    hits = store.search([0.1, 0.2], k=3)
    assert len(hits) == 1 and hits[0].parent_id == "doc.a#p1" and hits[0].distance == 0.12
    assert any("CREATE TABLE" in (c[0] or "") for c in store.conn.calls)


def test_long_doc_tool_is_opt_in(db_path):
    from agent.agent import Flags, build
    from core.config import Config
    a = build(Config(db_path=db_path), llm=ScriptedLLM([]))
    assert "retrieve_long_doc" not in [t.name for t in a.session.tools()]
    b = build(Config(db_path=db_path), llm=ScriptedLLM([]), flags=Flags(long_docs=True))
    assert "retrieve_long_doc" in [t.name for t in b.session.tools()]
    res = b.session.retrieve_long_doc("定制商品可以退货吗")
    assert "定制刻字商品" in res.content
