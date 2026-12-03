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
