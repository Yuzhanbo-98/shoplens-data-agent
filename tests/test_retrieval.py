from agent.retrieval import BM25, Retriever, tokenize, top_sources


def test_tokenize_mixes_cjk_bigrams_and_words():
    t = tokenize("10 月净销售额 net sales")
    assert "销售" in t and "net" in t and "10" in t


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
