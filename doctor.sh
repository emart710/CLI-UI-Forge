#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

if command -v python3 >/dev/null 2>&1; then
  python3 --version
  echo "Python: ok"
else
  echo "Python: missing" >&2
  exit 1
fi

if command -v git >/dev/null 2>&1; then
  echo "Git: ok"
else
  echo "Git: missing" >&2
fi

if [ -d "$ROOT_DIR/.venv" ]; then
  echo "Virtual environment: present"
else
  echo "Virtual environment: missing"
fi

if [ -d "$HOME/.local/share/applications" ]; then
  echo "Desktop entry directory: ok"
else
  echo "Desktop entry directory: missing" >&2
fi

python3 - <<'PY'
import ipaddress
import json
import os
import shutil
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_MODEL = "qwen2.5-coder:1.5b"
DEFAULT_BASE_URL = "http://127.0.0.1:11434"


def load_settings():
    path = Path.home() / ".local" / "share" / "cli-ui-forge" / "local_ai_settings.json"
    try:
        payload = json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        payload = {}
    return payload if isinstance(payload, dict) else {}


def loopback(url):
    parsed = urllib.parse.urlparse(url)
    if parsed.hostname == "localhost":
        return True
    if not parsed.hostname:
        return False
    try:
        return ipaddress.ip_address(parsed.hostname).is_loopback
    except ValueError:
        return False


def memory_mb():
    if not hasattr(os, "sysconf"):
        return None
    try:
        return int((os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")) / (1024 * 1024))
    except (OSError, ValueError):
        return None


settings = load_settings()
base_url = str(settings.get("ollama_base_url") or DEFAULT_BASE_URL).rstrip("/")
model = str(settings.get("selected_model") or DEFAULT_MODEL)
print(f"Ollama executable: {'ok' if shutil.which('ollama') else 'missing'}")
print(f"Ollama endpoint: {base_url}")
print(f"Ollama endpoint local: {'yes' if loopback(base_url) else 'no - requires explicit approval'}")
available_memory = memory_mb()
print(f"Available memory: {available_memory} MB" if available_memory is not None else "Available memory: unknown")
try:
    with urllib.request.urlopen(base_url + "/api/tags", timeout=1.5) as response:
        payload = json.loads(response.read().decode("utf-8"))
    models = sorted(item["name"] for item in payload.get("models", []) if isinstance(item, dict) and isinstance(item.get("name"), str))
    print("Ollama service: reachable")
    print("Installed models: " + (", ".join(models) if models else "none"))
    print(f"Configured model: {model} ({'available' if model in models else 'missing'})")
except (OSError, TimeoutError, urllib.error.URLError, json.JSONDecodeError) as exc:
    print(f"Ollama service: not reachable ({exc})")
    print(f"Configured model: {model} (not checked)")
    print("CLI UI Forge still works without the AI guide. Install the optional model to receive natural-language explanations.")
    print(f"Suggested model install: ollama pull {DEFAULT_MODEL}")

data_dir = Path(os.environ.get("CLI_UI_FORGE_DATA_DIR") or Path.home() / ".local" / "share" / "cli-ui-forge")
db_path = data_dir / "state.sqlite3"
snapshot_dir = data_dir / "snapshots"
try:
    from cli_ui_forge.brain.embeddings import OptionalEmbeddingBackend
    from cli_ui_forge.brain.skills import SkillRegistry
    from cli_ui_forge.storage import Storage

    storage = Storage(db_path)
    brain = storage.brain()
    studio = storage.studio()
    registry = SkillRegistry(Path.cwd() / "skills", brain)
    skills = registry.register_builtins()
    invalid_skills = registry.invalid_skills()
    brain_status = brain.status()
    studio_status = studio.status()
    embedding_status = OptionalEmbeddingBackend(enabled=False).status()
    try:
        json.dumps(brain.export_project("cli-ui-forge"))
        export_health = "ok"
    except (TypeError, ValueError, sqlite3.Error) as exc:
        export_health = f"failed ({exc})"
    pending_candidates = len(
        [
            item
            for item in brain.list_candidates()
            if item.get("status") in {"candidate", "testing", "more_evidence_requested"}
        ]
    )
    quarantined_skills = len([item for item in skills if item.status == "quarantined"])
    print(f"Brain schema version: {brain_status.schema_version}")
    print(f"Brain database integrity: {brain_status.database_integrity}")
    print(f"Brain FTS5 status: {'available' if brain_status.fts5_available else 'unavailable'}")
    print(f"sqlite-vec availability: {'available' if brain_status.sqlite_vec_available else 'not installed'}")
    print(f"Embedding backend: {embedding_status.backend}")
    print(f"Embedding model availability: {'available' if embedding_status.model_available else 'not configured'}")
    print(f"Memory size: {brain_status.memory_size_bytes} bytes")
    print(f"Snapshot directory: {snapshot_dir}")
    print(f"Skill count: {len(skills)}")
    print(f"Invalid skills: {len(invalid_skills)}")
    print(f"Quarantined skills: {quarantined_skills}")
    print(f"Pending migrations: {brain_status.pending_migrations}")
    print(f"Pending candidates: {pending_candidates}")
    print(f"Last successful evaluation: {brain_status.last_successful_evaluation or 'none'}")
    print(f"Memory export health: {export_health}")
    print(f"Studio schema version: {studio_status['schema_version']}")
    print(f"Studio projects: {studio_status['projects']}")
    print(f"Studio provenance records: {studio_status['provenance_records']}")
except Exception as exc:
    print(f"Second Brain checks: unavailable ({exc})")
PY
