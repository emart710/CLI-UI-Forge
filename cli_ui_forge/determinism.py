from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any


def stable_json(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def content_hash(payload: Any) -> str:
    return hashlib.sha256(stable_json(payload).encode("utf-8")).hexdigest()


def deterministic_id(prefix: str, payload: Any) -> str:
    return f"{prefix}_{content_hash(payload)[:24]}"


def random_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"
