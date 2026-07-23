from __future__ import annotations

from typing import Any

from .models import MemoryEvent
from .repository import BrainRepository


def capture_event(repository: BrainRepository, event_type: str, payload: dict[str, Any], **kwargs: Any) -> MemoryEvent:
    return repository.append_event(event_type, payload, **kwargs)
