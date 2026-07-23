from __future__ import annotations

from typing import Any

from .models import FeedbackRecord
from .repository import BrainRepository


def record_feedback(
    repository: BrainRepository,
    feedback_type: str,
    target_type: str,
    target_id: str,
    rating: str,
    payload: dict[str, Any] | None = None,
    project_id: str = "cli-ui-forge",
) -> FeedbackRecord:
    return repository.add_feedback(feedback_type, target_type, target_id, rating, payload, project_id=project_id)
