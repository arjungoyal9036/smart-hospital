"""Retrieval-augmented generation over the hospital knowledge base (data/knowledge_base/*.md).

* Azure: Azure AI Search index (SEARCH_ENDPOINT / SEARCH_INDEX, hybrid keyword + vector with the
  embedding deployment) built by agents/rag/ingest_azure.py.
* Local: an in-process BM25 index over the same chunks.
Every hit carries a citation id `kb:<doc>#<section>` and the document title. Spans: rag.retrieve
(index, k, hits, latency_ms); metrics sh.rag.latency_ms and sh.rag.empty."""
from __future__ import annotations

import math
import os
import re
import time
from collections import Counter
from pathlib import Path

from common import telemetry
from common.config import ROOT, env
from common.logging import log

KB_DIR = ROOT / "data" / "knowledge_base"
_TOKEN = re.compile(r"[a-z0-9]+")
STOP = set("the a an and or of to in for is are be with on at by as it its this that your you i my me can do does "
           "what when where how which who will from if not no any all am".split())


# Retrieval variant: "stem" (default, variant B) folds simple English suffixes so "park" matches "Parking";
# "exact" (variant A) matches surface words only. Both were evaluated - see docs/design-note.md section 6.
RAG_VARIANT = os.getenv("RAG_VARIANT", "stem")


def stem(w: str) -> str:
    for suf in ("ments", "ment", "ings", "ing", "ions", "ion", "ies", "es", "ed", "s"):
        if len(w) >= len(suf) + 3 and w.endswith(suf) and not w.endswith("ss"):
            w = w[: -len(suf)] + ("y" if suf == "ies" else "")
            break
    return w


def tokens(text: str, variant: str | None = None) -> list[str]:
    ws = [t for t in _TOKEN.findall((text or "").lower()) if t not in STOP]
    return [stem(t) for t in ws] if (variant or RAG_VARIANT) == "stem" else ws


def citation_id(doc: str, section: str) -> str:
    """Citation id `kb:<doc>#<section-slug>` - identical for local and Azure hits."""
    return f"kb:{doc}#{re.sub(r'[^a-z0-9]+', '-', section.strip().lower()).strip('-')}"


def load_chunks() -> list[dict]:
    chunks = []
    for p in sorted(KB_DIR.glob("*.md")):
        text = p.read_text(encoding="utf-8")
        coll = re.search(r"^collection:\s*(\w+)", text, re.M)
        title = re.search(r"^title:\s*(.+)$", text, re.M)
        for sec in re.split(r"^## ", text, flags=re.M)[1:]:
            head, _, body = sec.partition("\n")
            code = head.split(" ")[0] if re.match(r"^[A-Z]+-[A-Z0-9]+", head) else None
            chunks.append({"id": citation_id(p.stem, head), "doc": p.stem, "title": title.group(1).strip() if title else p.stem,
                           "section": head.strip(), "code": code, "collection": coll.group(1) if coll else "general",
                           "text": body.strip()})
    return chunks


class LocalIndex:
    def __init__(self):
        self.chunks = load_chunks()
        self.tf = [Counter(tokens(c["section"] + " " + c["section"] + " " + c["text"])) for c in self.chunks]
        self.len = [sum(t.values()) for t in self.tf]
        self.avg = sum(self.len) / max(len(self.len), 1)
        df = Counter()
        for t in self.tf:
            df.update(t.keys())
        n = len(self.chunks)
        self.idf = {w: math.log(1 + (n - f + 0.5) / (f + 0.5)) for w, f in df.items()}

    def search(self, query: str, k: int = 4, collections: list[str] | None = None, min_score: float = 1.0):
        q = tokens(query)
        scored = []
        for i, c in enumerate(self.chunks):
            if collections and c["collection"] not in collections:
                continue
            s = 0.0
            for w in q:
                f = self.tf[i].get(w, 0)
                if f:
                    s += self.idf.get(w, 0) * f * 2.2 / (f + 1.2 * (0.25 + 0.75 * self.len[i] / self.avg))
            if s >= min_score:
                scored.append((s, c))
        scored.sort(key=lambda x: -x[0])
        return [{**c, "score": round(s, 2)} for s, c in scored[:k]]

    def by_code(self, code: str):
        return next((c for c in self.chunks if c["code"] == code), None)


_index: LocalIndex | None = None


def index() -> LocalIndex:
    global _index
    if _index is None:
        _index = LocalIndex()
    return _index


def retrieve(query: str, k: int = 4, collections: list[str] | None = None, agent: str = "unknown",
             min_score: float = 1.0) -> list[dict]:
    t0 = time.perf_counter()
    name = env("SEARCH_INDEX", "kb-smarthospital")
    with telemetry.span("rag.retrieve", index=name, k=k, agent=agent) as sp:
        if env("SEARCH_ENDPOINT"):
            hits = _azure_search(query, k, collections)
        else:
            hits = index().search(query, k, collections, min_score)
        ms = (time.perf_counter() - t0) * 1000
        sp.set_attribute("hits", len(hits))
        sp.set_attribute("latency_ms", round(ms, 2))
    telemetry.histogram("sh.rag.latency_ms", ms, agent=agent)
    if not hits:
        telemetry.counter("sh.rag.empty", agent=agent)
    return hits


def cite(code: str) -> dict | None:
    c = index().by_code(code)
    return {"id": c["id"], "title": c["title"], "section": c["section"], "text": c["text"]} if c else None


# Azure AI Search index schema (shared with agents/rag/ingest_azure.py, which builds the index).
VECTOR_FIELD = "vector"
VECTOR_DIMENSIONS = 1536  # text-embedding-3-small
SELECT_FIELDS = ["id", "doc", "title", "section", "code", "collection", "text"]


def embed_deployment() -> str:
    return env("EMBED_DEPLOYMENT", "embed")


def search_doc_key(citation: str) -> str:
    """Azure Search keys allow only letters, digits, '_', '-', '='; the citation id is kept in doc/section."""
    return citation.replace(":", "_").replace("#", "__")


def _aoai_client():  # pragma: no cover - Azure only
    from azure.identity import DefaultAzureCredential, get_bearer_token_provider
    from openai import AzureOpenAI
    kw = dict(azure_endpoint=env("AOAI_ENDPOINT"), api_version=env("AOAI_EMBED_API_VERSION", "2024-10-21"))
    if env("AOAI_API_KEY"):
        kw["api_key"] = env("AOAI_API_KEY")
    else:
        kw["azure_ad_token_provider"] = get_bearer_token_provider(DefaultAzureCredential(),
                                                                  "https://cognitiveservices.azure.com/.default")
    return AzureOpenAI(**kw)


def embed(text: str) -> list[float]:
    """Embeds the query with the Azure OpenAI embedding deployment (managed identity, like agents/shared/llm.py)."""
    with telemetry.span("llm.embed", deployment=embed_deployment()):
        return _aoai_client().embeddings.create(model=embed_deployment(), input=text).data[0].embedding


def _search_client():  # pragma: no cover - Azure only
    from azure.identity import DefaultAzureCredential
    from azure.search.documents import SearchClient
    return SearchClient(env("SEARCH_ENDPOINT"), env("SEARCH_INDEX", "kb-smarthospital"), DefaultAzureCredential())


def _azure_search(query, k, collections):
    """Hybrid retrieval: BM25 keyword (search_text) + vector (VectorizedQuery on the `vector` field), fused by
    Azure AI Search with Reciprocal Rank Fusion. Falls back to keyword-only if the query cannot be embedded."""
    client = _search_client()
    flt = " or ".join(f"collection eq '{c}'" for c in collections) if collections else None
    kw = dict(search_text=query, top=k, filter=flt, query_type="simple", select=SELECT_FIELDS)
    mode = "hybrid"
    try:
        if not env("AOAI_ENDPOINT"):
            raise RuntimeError("AOAI_ENDPOINT not set")
        from azure.search.documents.models import VectorizedQuery
        kw["vector_queries"] = [VectorizedQuery(vector=embed(query), k_nearest_neighbors=max(k, 5), fields=VECTOR_FIELD)]
    except Exception as exc:  # embedding unavailable (throttled, not deployed, no endpoint): keyword only
        mode = "keyword"
        telemetry.counter("sh.rag.embed_fallback", reason=type(exc).__name__)
        log("rag.embed_failed", "WARNING", error_code="RAG_EMBED_FALLBACK", exception=type(exc).__name__)
    res = client.search(**kw)
    telemetry.counter("sh.rag.queries", mode=mode)
    return [{"id": citation_id(r["doc"], r["section"]), "doc": r["doc"], "title": r["title"], "section": r["section"],
             "code": r.get("code"), "collection": r["collection"], "text": r["text"], "score": r["@search.score"]}
            for r in res]


__all__ = ["retrieve", "cite", "load_chunks", "index", "Path"]
