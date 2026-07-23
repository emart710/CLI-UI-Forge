from __future__ import annotations

from .repository import BrainRepository


def create_snapshot(repository: BrainRepository, reason: str = "manual") -> str:
    return repository.create_snapshot(reason)


def restore_snapshot(repository: BrainRepository, snapshot_id: str) -> None:
    repository.restore_snapshot(snapshot_id)
