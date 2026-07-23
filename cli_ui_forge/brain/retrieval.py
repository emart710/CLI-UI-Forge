from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .models import SearchResult
from .repository import BrainRepository


@dataclass
class RetrievalRequest:
    query: str
    project_id: str = ""
    framework: str = ""
    language: str = ""
    trust_level: str = ""
    limit: int = 10
    semantic: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


class KeywordRetriever:
    def __init__(self, repository: BrainRepository) -> None:
        self.repository = repository

    def search(self, request: RetrievalRequest) -> list[SearchResult]:
        return self.repository.search(
            request.query,
            {
                "project_id": request.project_id,
                "trust_level": request.trust_level,
                **request.metadata,
            },
            limit=request.limit,
        )


class MetadataRetriever:
    def __init__(self, repository: BrainRepository) -> None:
        self.repository = repository

    def search(self, request: RetrievalRequest) -> list[SearchResult]:
        query = " ".join(part for part in (request.query, request.framework, request.language) if part)
        return self.repository.search(
            query,
            {"project_id": request.project_id, "trust_level": request.trust_level},
            limit=request.limit,
        )


class SemanticRetriever:
    def __init__(self, repository: BrainRepository, backend: Any | None = None) -> None:
        self.repository = repository
        self.backend = backend

    def search(self, request: RetrievalRequest) -> list[SearchResult]:
        if self.backend is not None and bool(getattr(self.backend, "enabled", False)):
            results = self.backend.search(self.repository, request)
            backend_name = str(getattr(self.backend, "name", "custom"))
            for result in results:
                result.provenance["semantic_backend"] = backend_name
            return results
        # sqlite-vec / fastembed are optional v0.3 adapters. Until configured, semantic search
        # intentionally degrades to keyword retrieval and records the provenance in result metadata.
        results = self.repository.search(request.query, {"project_id": request.project_id}, limit=request.limit)
        for result in results:
            result.provenance["semantic_backend"] = "disabled"
        return results


class Reranker:
    def rerank(self, results: list[SearchResult]) -> list[SearchResult]:
        def score(result: SearchResult) -> tuple[int, float, str]:
            trust_bonus = 0 if result.trust_level in {"rejected", "quarantined"} else 1
            return (trust_bonus, -result.score, result.item_id)

        return sorted(results, key=score, reverse=True)


class HybridRetriever:
    def __init__(self, repository: BrainRepository) -> None:
        self.keyword = KeywordRetriever(repository)
        self.metadata = MetadataRetriever(repository)
        self.semantic = SemanticRetriever(repository)
        self.reranker = Reranker()

    def search(self, request: RetrievalRequest) -> list[SearchResult]:
        seen: dict[str, SearchResult] = {}
        for retriever in (self.keyword, self.metadata, self.semantic if request.semantic else None):
            if retriever is None:
                continue
            for result in retriever.search(request):
                seen.setdefault(f"{result.item_type}:{result.item_id}", result)
        return self.reranker.rerank(list(seen.values()))[: request.limit]
