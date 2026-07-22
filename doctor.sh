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
PY
