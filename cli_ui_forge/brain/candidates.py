from __future__ import annotations

from .models import LessonCandidate
from .repository import BrainRepository


def list_candidates(repository: BrainRepository, project_id: str | None = None) -> list[dict[str, object]]:
    return repository.list_candidates(project_id)


def store_candidate(
    repository: BrainRepository, candidate: LessonCandidate, project_id: str = "cli-ui-forge"
) -> LessonCandidate:
    return repository.create_candidate(candidate, project_id=project_id)
