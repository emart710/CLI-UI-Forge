from __future__ import annotations

import json
from pathlib import Path

from .repository import BrainRepository


def export_to_path(repository: BrainRepository, path: Path, project_id: str | None = None) -> Path:
    target = path.expanduser().resolve()
    if target.exists() and target.is_dir():
        raise ValueError("Export path must be a file, not a directory.")
    payload = repository.export_project(project_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2, sort_keys=True), "utf-8")
    return target


def import_from_path(repository: BrainRepository, path: Path) -> None:
    source = path.expanduser().resolve()
    if not source.is_file():
        raise ValueError("Import path must be an existing file.")
    payload = json.loads(source.read_text("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Import file must contain a JSON object.")
    repository.import_payload(payload)
