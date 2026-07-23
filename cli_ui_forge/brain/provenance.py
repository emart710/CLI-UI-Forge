from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any


def stable_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def content_hash(value: Any) -> str:
    return hashlib.sha256(stable_json(value).encode("utf-8")).hexdigest()


def deterministic_id(prefix: str, value: Any) -> str:
    digest = content_hash(value)
    return f"{prefix}_{digest[:24]}"


def random_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"
