"""Azure AI Search retrieval (agents/rag._azure_search) with the Azure SDK mocked: hybrid keyword + vector
query on the index's vector field, keyword-only fallback when embedding fails, local citation ids."""
from __future__ import annotations

import sys
import types

import pytest

from agents import rag

HIT = {"id": "kb_hospital_faq__visiting-hours", "doc": "hospital_faq", "title": "Hospital FAQ", "section": "Visiting hours",
       "code": None, "collection": "faq", "text": "Visiting hours are 4-7 pm.", "@search.score": 0.03}


class FakeSearch:
    def __init__(self):
        self.kw = None

    def search(self, **kw):
        self.kw = kw
        return [HIT]


@pytest.fixture()
def azure(monkeypatch):
    models = types.ModuleType("azure.search.documents.models")

    class VectorizedQuery:
        def __init__(self, vector, k_nearest_neighbors, fields):
            self.vector, self.k_nearest_neighbors, self.fields = vector, k_nearest_neighbors, fields
    models.VectorizedQuery = VectorizedQuery
    monkeypatch.setitem(sys.modules, "azure.search.documents.models", models)
    monkeypatch.setenv("SEARCH_ENDPOINT", "https://search.example")
    monkeypatch.setenv("AOAI_ENDPOINT", "https://aoai.example")
    client = FakeSearch()
    monkeypatch.setattr(rag, "_search_client", lambda: client)
    return client


def test_hybrid_query_uses_keyword_and_vector(azure, monkeypatch):
    monkeypatch.setattr(rag, "embed", lambda text: [0.1] * rag.VECTOR_DIMENSIONS)
    hits = rag.retrieve("visiting hours", k=2, collections=["faq"], agent="test")
    kw = azure.kw
    assert kw["search_text"] == "visiting hours" and kw["top"] == 2 and kw["filter"] == "collection eq 'faq'"
    (vq,) = kw["vector_queries"]
    assert vq.fields == rag.VECTOR_FIELD == "vector" and len(vq.vector) == rag.VECTOR_DIMENSIONS
    # citation id is the same format as the local index (not the sanitised search key)
    assert hits[0]["id"] == "kb:hospital_faq#visiting-hours"
    assert rag.search_doc_key(hits[0]["id"]) == HIT["id"]


def test_falls_back_to_keyword_when_embedding_fails(azure, monkeypatch):
    def boom(text):
        raise RuntimeError("429")
    monkeypatch.setattr(rag, "embed", boom)
    hits = rag.retrieve("visiting hours", k=2, agent="test")
    assert "vector_queries" not in azure.kw and azure.kw["search_text"] == "visiting hours" and azure.kw["filter"] is None
    assert hits and hits[0]["title"] == "Hospital FAQ"


def test_local_chunk_ids_match_azure_citation_format():
    for c in rag.load_chunks():
        assert c["id"] == rag.citation_id(c["doc"], c["section"])
