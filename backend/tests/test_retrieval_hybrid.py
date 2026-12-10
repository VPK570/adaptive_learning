from unittest.mock import AsyncMock, patch

import pytest

from app.config import settings


@pytest.mark.asyncio
async def test_bm25_returns_match_missed_by_vector_threshold(surreal_db, monkeypatch):
    from app.rag import RAGPipeline

    dim = settings.EMBEDDING_DIM or 2048
    monkeypatch.setattr(settings, "RERANK_ENABLED", False)
    rows = [
        {
            "course_code": "HYB101", "source_title": "Logic", "topic": "gates", "page": 1,
            "text": "logic gates combine boolean signals", "embedding": [0.1] * dim,
            "content_type": "text",
        },
        {
            "course_code": "HYB101", "source_title": "Biology", "topic": "embryos", "page": 2,
            "text": "zebrafish embryos develop rapidly", "embedding": [-0.1] * dim,
            "content_type": "text",
        },
    ]
    await surreal_db.query("INSERT INTO text_chunk $rows", {"rows": rows})

    with patch("app.rag.client.embed_text", new=AsyncMock(return_value=[0.1] * dim)):
        hits = await RAGPipeline().retrieve("zebrafish", "HYB101", top_k=5)

    assert "Biology" in [h["source_title"] for h in hits]
    assert all(h["chunk_id"] for h in hits)
