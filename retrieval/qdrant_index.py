"""Vector-search backend, wrapping qdrant_client's FastEmbed convenience API
(`.add()`/`.query()` - auto-embeds text locally via fastembed/onnxruntime,
no torch, no separate embedding step to manage).

Works against either an embedded local instance (`path=...`, no server
needed - used for development, since Docker isn't reliably available in
every environment this runs in) or a real Qdrant server (`url=...`, what the
containerized app uses). Same class either way.
"""

from __future__ import annotations

from typing import Any

from qdrant_client import QdrantClient

from retrieval.filters import to_qdrant_filter
from retrieval.records import IndexedChunk, SearchResult

DEFAULT_EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"


class QdrantIndex:
    def __init__(
        self,
        collection_name: str = "birds",
        path: str | None = ".qdrant_local",
        url: str | None = None,
        embedding_model: str = DEFAULT_EMBEDDING_MODEL,
    ):
        self._client = QdrantClient(url=url) if url else QdrantClient(path=path)
        self._client.set_model(embedding_model)
        self._collection_name = collection_name

    def build(self, records: list[IndexedChunk], rebuild: bool = False) -> None:
        """Create the collection and embed+upsert every record.

        Idempotent by default: if the collection already exists with the
        expected point count, this is a no-op, so re-running the build
        script during development doesn't re-embed ~1000 chunks every time.
        Pass rebuild=True to force a full re-embed (e.g. after re-chunking).
        """
        exists = self._client.collection_exists(self._collection_name)
        if exists and not rebuild and self._client.count(self._collection_name).count == len(records):
            return

        if exists:
            self._client.delete_collection(self._collection_name)

        self._client.create_collection(
            self._collection_name,
            vectors_config=self._client.get_fastembed_vector_params(),
        )
        # .add()/.query() are flagged deprecated in favor of upsert()/
        # query_points() + models.Document (qdrant-client 1.18.0 warns but
        # still supports both) - kept here for the simpler course-native
        # call shape; if a future qdrant-client upgrade removes them, swap
        # to the upsert()/query_points() form.
        self._client.add(
            self._collection_name,
            documents=[r.text for r in records],
            metadata=[r.model_dump(mode="json") for r in records],
            # Qdrant point IDs must be an unsigned int or a UUID, not an
            # arbitrary string - the human-readable chunk id lives in the
            # payload (metadata) instead, not as the point id.
            ids=list(range(len(records))),
        )

    def search(self, query: str, limit: int = 5, filters: dict[str, Any] | None = None) -> list[SearchResult]:
        responses = self._client.query(
            self._collection_name,
            query_text=query,
            query_filter=to_qdrant_filter(filters),
            limit=limit,
        )
        return [SearchResult(record=IndexedChunk(**r.metadata), score=r.score) for r in responses]
