from agent.retrieval import BM25, Retriever, tokenize, top_sources


def test_tokenize_mixes_cjk_bigrams_and_words():
    t = tokenize("10 月净销售额 net sales")
    assert "销售" in t and "net" in t
    assert "10" not in t                      # 纯数字不进索引（会和 SQL 里的日期乱匹配）
    assert tokenize("orders")[0] == tokenize("order")[0]
    assert tokenize("netos") == tokenize("netas")


def test_example_links_pull_in_definitions():
    from agent.retrieval import Chunk, Retriever, top_sources
    chunks = [Chunk("metric.x#def", "metric.x", "metric", "指标 x：复购率"),
              Chunk("table.t", "table.t", "table", "某张表"),
              Chunk("ex.1", "ex.1", "example", "问题：老客户回头再买的比例", uses=("metric.x",))]
    hits = Retriever(chunks=chunks).search("老客户回头再买的比例", k=5)
    assert top_sources(hits, 1) == ["metric.x"]   # 字面上只和例子像，但顺着链接找到了口径
    assert hits[-1].kind == "example"             # 例子排在定义后面


def test_bm25_prefers_matching_doc():
    bm = BM25([tokenize("净销售额 定义"), tokenize("复购率 定义")])
    s = bm.scores(tokenize("净销售额"))
    assert s[0] > s[1]


def test_multilingual_metric_recall():
    r = Retriever()
    assert "metric.net_sales" in top_sources(r.search("10 月净销售额是多少？", 8), 3)
    assert "metric.refund_rate" in top_sources(r.search("¿Cuál fue la tasa de reembolso en octubre?", 8), 3)
    assert "metric.repeat_rate" in top_sources(r.search("What is the repeat purchase rate?", 8), 3)


def test_hybrid_with_fake_embedder(tmp_path):
    class Fake:
        model = "fake"

        def embed(self, texts):
            return [[float("净销售额" in t), float("复购" in t), 1.0] for t in texts]

    r = Retriever(embedder=Fake(), cache_path=tmp_path / "c.json")
    hits = r.search("净销售额", 5)
    assert hits[0].source.startswith("metric.")
    assert (tmp_path / "c.json").exists()


def test_examples_do_not_leak_eval_questions():
    """例子和评测题的字面重合度要低（Jaccard < 0.5），否则等于泄题。"""
    import yaml
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    ex = yaml.safe_load((root / "knowledge" / "examples.yaml").read_text(encoding="utf-8"))
    qs = [q for f in ("cases.yaml", "holdout.yaml")
          for c in yaml.safe_load((root / "evals" / f).read_text(encoding="utf-8"))
          for q in (c.get("turns") or [c["question"]])]
    for e in ex:
        a = set(tokenize(e["question"]))
        for q in qs:
            b = set(tokenize(q))
            assert len(a & b) / len(a | b) < 0.5, (e["id"], q)
