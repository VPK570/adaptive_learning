from app.rag import rerank_order


def test_rerank_order_sorts_by_score_and_truncates():
    docs = [{"text": "a"}, {"text": "b"}, {"text": "c"}]
    results = [
        {"index": 2, "relevance_score": 0.9},
        {"index": 0, "relevance_score": 0.5},
        {"index": 1, "relevance_score": 0.1},
    ]
    assert [d["text"] for d in rerank_order(docs, results, 2)] == ["c", "a"]


def test_rerank_order_keeps_input_order_without_results():
    docs = [{"text": "a"}, {"text": "b"}, {"text": "c"}]
    assert [d["text"] for d in rerank_order(docs, [], 2)] == ["a", "b"]


def test_rrf_fuse_rewards_agreement_and_dedupes():
    from app.rag import rrf_fuse

    vector = [{"id": "a", "text": "A"}, {"id": "b", "text": "B"}]
    bm25 = [{"id": "b", "text": "B"}, {"id": "c", "text": "C"}]
    fused = rrf_fuse([vector, bm25], rrf_k=60)
    assert [d["id"] for d in fused] == ["b", "a", "c"]


def test_diversify_by_source_caps_and_backfills():
    from app.rag import diversify_by_source

    docs = [{"source_title": "A", "n": i} for i in range(5)] + [{"source_title": "B", "n": 5}]
    picked = diversify_by_source(docs, k=4, max_per_source=2)
    assert len(picked) == 4
    assert [d["n"] for d in picked[:3]] == [0, 1, 5]
