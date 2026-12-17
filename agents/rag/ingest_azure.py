"""Build the Azure AI Search index for the knowledge base (Phase 12 step 2).

    SEARCH_ENDPOINT=... AOAI_ENDPOINT=... EMBED_DEPLOYMENT=embed python -m agents.rag.ingest_azure

Chunks every data/knowledge_base/*.md file by '## ' section, embeds each chunk with the Azure OpenAI
embedding deployment and uploads it with metadata (doc, title, section, code, collection) so answers can
cite their source. Uses managed identity / az login (DefaultAzureCredential); no keys in code."""
from __future__ import annotations

import os

from agents.rag import VECTOR_DIMENSIONS, VECTOR_FIELD, embed_deployment, load_chunks, search_doc_key


def main() -> None:  # pragma: no cover - requires Azure
    from azure.identity import DefaultAzureCredential, get_bearer_token_provider
    from azure.search.documents import SearchClient
    from azure.search.documents.indexes import SearchIndexClient
    from azure.search.documents.indexes.models import (HnswAlgorithmConfiguration, SearchableField, SearchField,
                                                       SearchFieldDataType, SearchIndex, SimpleField, VectorSearch,
                                                       VectorSearchProfile)
    from openai import AzureOpenAI

    cred = DefaultAzureCredential()
    endpoint, name = os.environ["SEARCH_ENDPOINT"], os.getenv("SEARCH_INDEX", "kb-smarthospital")
    fields = [SimpleField(name="id", type=SearchFieldDataType.String, key=True),
              SimpleField(name="doc", type=SearchFieldDataType.String, filterable=True),
              SearchableField(name="title", type=SearchFieldDataType.String),
              SearchableField(name="section", type=SearchFieldDataType.String),
              SimpleField(name="code", type=SearchFieldDataType.String, filterable=True),
              SimpleField(name="collection", type=SearchFieldDataType.String, filterable=True),
              SearchableField(name="text", type=SearchFieldDataType.String),
              SearchField(name=VECTOR_FIELD, type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
                          searchable=True, vector_search_dimensions=VECTOR_DIMENSIONS, vector_search_profile_name="hnsw")]
    SearchIndexClient(endpoint, cred).create_or_update_index(SearchIndex(
        name=name, fields=fields, vector_search=VectorSearch(profiles=[VectorSearchProfile(name="hnsw", algorithm_configuration_name="alg")],
                                                             algorithms=[HnswAlgorithmConfiguration(name="alg")])))
    aoai = AzureOpenAI(azure_endpoint=os.environ["AOAI_ENDPOINT"], api_version="2024-10-21",
                       azure_ad_token_provider=get_bearer_token_provider(cred, "https://cognitiveservices.azure.com/.default"))
    docs = []
    for c in load_chunks():
        vec = aoai.embeddings.create(model=embed_deployment(),
                                     input=f"{c['section']}\n{c['text']}").data[0].embedding
        docs.append({**{k: c[k] for k in ("doc", "title", "section", "code", "collection", "text")},
                     "id": search_doc_key(c["id"]), VECTOR_FIELD: vec})
    SearchClient(endpoint, name, cred).upload_documents(docs)
    print(f"indexed {len(docs)} chunks into {name}")


if __name__ == "__main__":
    main()
