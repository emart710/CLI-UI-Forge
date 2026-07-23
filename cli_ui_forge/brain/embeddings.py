from __future__ import annotations

from dataclasses import dataclass


@dataclass
class EmbeddingStatus:
    enabled: bool
    backend: str
    model: str
    model_available: bool
    offline_ready: bool
    message: str

    def to_dict(self) -> dict[str, object]:
        return {
            "enabled": self.enabled,
            "backend": self.backend,
            "model": self.model,
            "model_available": self.model_available,
            "offline_ready": self.offline_ready,
            "message": self.message,
        }


class OptionalEmbeddingBackend:
    def __init__(self, enabled: bool = False, model: str = "") -> None:
        self.enabled = enabled
        self.model = model

    def status(self) -> EmbeddingStatus:
        if not self.enabled:
            return EmbeddingStatus(
                enabled=False,
                backend="disabled",
                model=self.model,
                model_available=False,
                offline_ready=False,
                message="Semantic embeddings are disabled until a local model is explicitly approved.",
            )
        try:
            import fastembed  # type: ignore[import-not-found]  # noqa: F401
        except ImportError:
            return EmbeddingStatus(
                enabled=True,
                backend="fastembed",
                model=self.model,
                model_available=False,
                offline_ready=False,
                message="fastembed is not installed; keyword and metadata retrieval remain active.",
            )
        return EmbeddingStatus(
            enabled=True,
            backend="fastembed",
            model=self.model,
            model_available=bool(self.model),
            offline_ready=bool(self.model),
            message="fastembed is installed; model use still requires explicit local approval.",
        )
