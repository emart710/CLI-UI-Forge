from __future__ import annotations

import argparse
import html
import json
import os
import secrets
import shlex
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast

from .ai import DEFAULT_MODEL
from .ai.models import AISettings, GuideRequest
from .ai.ollama_client import RECOMMENDED_MODELS, ensure_allowed_base_url, is_loopback_url, ollama_status
from .ai.provider import CancellationRegistry, LocalGuideService
from .analyzer import analyze
from .brain.episodes import episode_from_analysis
from .brain.evaluation import EvaluationService
from .brain.feedback import record_feedback
from .brain.promotion import PromotionService
from .brain.retrieval import HybridRetriever, RetrievalRequest
from .brain.skills import SkillRegistry, default_skills_root
from .discovery import DiscoveryService
from .generator import generate_app
from .models import Analysis
from .storage import Storage
from .studio import RepoToAppStudio

ANALYSES: dict[str, Analysis] = {}
CSRF = secrets.token_urlsafe(24)
REPO_ROOT = Path(__file__).resolve().parents[1]
_STORAGE: Storage | None = None
_CANCELLATION = CancellationRegistry()


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def _data_dir() -> Path:
    configured = os.environ.get("CLI_UI_FORGE_DATA_DIR")
    return (
        Path(configured).expanduser().resolve() if configured else (Path.home() / ".local" / "share" / "cli-ui-forge")
    )


def get_storage() -> Storage:
    global _STORAGE
    if _STORAGE is None:
        _STORAGE = Storage(_data_dir() / "state.sqlite3")
    return _STORAGE


def get_brain():
    return get_storage().brain()


def get_studio() -> RepoToAppStudio:
    storage = get_storage()
    return RepoToAppStudio(storage.path, _data_dir(), storage.brain())


def get_discovery() -> DiscoveryService:
    storage = get_storage()
    return DiscoveryService(storage.path, _data_dir(), storage.brain())


def get_skill_registry() -> SkillRegistry:
    return SkillRegistry(default_skills_root(REPO_ROOT / "skills"), get_brain())


def load_ai_settings() -> AISettings:
    return AISettings.from_dict(get_storage().load_settings())


def save_ai_settings(settings: AISettings) -> None:
    storage = get_storage()
    storage.save_settings(settings.to_dict())
    config_path = _data_dir() / "local_ai_settings.json"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(json.dumps(settings.to_dict(), indent=2), "utf-8")


def page(body: str, title: str = "CLI UI Forge", guide_context: dict[str, Any] | None = None) -> bytes:
    context = guide_context or {"mode": "forge_guide", "projectId": "cli-ui-forge"}
    return f"""<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>
<title>{esc(title)}</title><style>
:root{{--bg:#090b0f;--card:#11151d;--card2:#171d25;--line:#2b3543;--text:#eef3f8;--muted:#a8b3c0;--accent:#57c7a3;--accent2:#7aa2ff;--warn:#f6c85f;--bad:#ef9a9a}}
*{{box-sizing:border-box}}body{{margin:0;background:linear-gradient(135deg,#090b0f,#141820 58%,#101818);color:var(--text);font:16px system-ui,sans-serif}}main{{max-width:1100px;margin:34px auto;padding:18px}}.card{{background:rgba(17,21,29,.95);border:1px solid var(--line);border-radius:8px;padding:25px;box-shadow:0 24px 90px #0009}}h1{{font-size:2rem;margin-top:0}}h2{{margin-top:28px}}input[type=text],input[type=number],select,textarea{{width:100%;padding:13px;border:1px solid #40516d;border-radius:8px;background:#090d14;color:var(--text);font-size:1rem}}textarea{{font-family:inherit;resize:vertical;min-height:96px}}button,.button{{display:inline-block;padding:12px 18px;border:0;border-radius:8px;background:linear-gradient(90deg,var(--accent),var(--accent2));font-weight:800;color:#06101a;cursor:pointer;margin-top:16px;text-decoration:none}}button.secondary,.button.secondary{{background:#242d39;color:var(--text);border:1px solid var(--line)}}code,pre{{background:#06080d;border:1px solid #253040;border-radius:8px}}code{{padding:2px 6px}}pre{{padding:14px;white-space:pre-wrap;overflow:auto;max-height:360px}}.muted{{color:var(--muted)}}.warn{{color:var(--warn)}}.bad{{color:var(--bad)}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px}}.mini{{padding:14px;background:var(--card2);border:1px solid var(--line);border-radius:8px}}.row{{display:flex;align-items:center;gap:10px;margin-top:13px;flex-wrap:wrap}}.row input{{width:auto}}table{{border-collapse:collapse;width:100%}}th,td{{padding:9px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}}a{{color:#9dc0ff}}</style></head><body><main><div class='card'>{body}</div></main>{assistant_markup(context)}</body></html>""".encode(
        "utf-8"
    )


def assistant_markup(context: dict[str, Any]) -> str:
    settings = load_ai_settings()
    try:
        status = ollama_status(settings)
    except Exception as exc:
        status_text = f"Status unavailable: {exc}"
        installed_models: list[str] = []
    else:
        if not settings.enable_local_ai:
            status_text = "Local AI disabled; deterministic guide ready"
        elif status.service_reachable and status.configured_model_available:
            status_text = f"Ollama ready: {status.configured_model}"
        elif status.service_reachable:
            status_text = "Ollama reachable; configured model missing"
        else:
            status_text = "Ollama unavailable; deterministic guide ready"
        installed_models = status.installed_models
    models = list(dict.fromkeys([settings.selected_model, *installed_models, *RECOMMENDED_MODELS]))
    model_options = "".join(
        f"<option value='{esc(model)}'{' selected' if model == settings.selected_model else ''}>{esc(model)}</option>"
        for model in models
    )
    suggested = _suggested_questions(str(context.get("mode", "forge_guide")), bool(context.get("failed")))
    chips = "".join(
        f"<button type='button' class='guide-chip' data-question='{esc(item)}'>{esc(item)}</button>"
        for item in suggested
    )
    context_json = json.dumps(context).replace("</", "<\\/")
    script = _assistant_script().replace("__GUIDE_CONTEXT__", context_json).replace("__CSRF__", CSRF)
    return f"""
<button type='button' id='guide-toggle' class='guide-toggle'>Ask Local Guide</button>
<aside id='guide-panel' class='guide-panel' aria-label='Local Guide' hidden>
  <div class='guide-head'><h2>Local Guide</h2><button type='button' id='guide-close' class='guide-icon' title='Close'>x</button></div>
  <div id='guide-status' class='guide-status'>{esc(status_text)}</div>
  <label for='guide-mode'>Mode</label>
  <select id='guide-mode'>
    <option value='forge_guide'>CLI UI Forge Guide</option>
    <option value='analyzed_application'>Analyzed Application Guide</option>
    <option value='form_assistant'>Form Assistant</option>
    <option value='error_explainer'>Error Explainer</option>
    <option value='documentation_assistant'>Documentation Assistant</option>
  </select>
  <label for='guide-level'>Explanation level</label>
  <select id='guide-level'>
    <option value='beginner'{" selected" if settings.explanation_level == "beginner" else ""}>Beginner</option>
    <option value='standard'{" selected" if settings.explanation_level == "standard" else ""}>Standard</option>
    <option value='technical'{" selected" if settings.explanation_level == "technical" else ""}>Technical</option>
  </select>
  <label for='guide-model'>Selected local model</label>
  <select id='guide-model'>{model_options}</select>
  <div class='guide-chips'>{chips}</div>
  <div id='guide-messages' class='guide-messages' aria-live='polite'></div>
  <textarea id='guide-input' rows='3' placeholder='Ask about this app, fields, command previews, or errors'></textarea>
  <div class='guide-actions'>
    <button type='button' id='guide-send'>Send</button>
    <button type='button' id='guide-stop' class='secondary'>Stop</button>
    <button type='button' id='guide-clear' class='secondary'>Clear</button>
    <button type='button' id='guide-copy' class='secondary'>Copy</button>
  </div>
  <details id='guide-evidence'><summary>Why this answer?</summary><div id='guide-evidence-body' class='guide-evidence-body'></div></details>
  <p><a href='/settings'>Local AI settings</a></p>
</aside>
<style>
.guide-toggle{{position:fixed;right:18px;bottom:18px;z-index:20;margin:0;box-shadow:0 10px 35px #0009}}
.guide-panel{{position:fixed;right:18px;bottom:76px;width:min(420px,calc(100vw - 36px));max-height:calc(100vh - 96px);overflow:auto;z-index:21;background:#11151d;border:1px solid var(--line);border-radius:8px;padding:16px;box-shadow:0 24px 90px #000c}}
.guide-head{{display:flex;align-items:center;justify-content:space-between;gap:12px}}.guide-head h2{{margin:0}}.guide-icon{{padding:6px 10px;margin:0;background:#242d39;color:var(--text);border:1px solid var(--line)}}.guide-status{{margin:10px 0;padding:10px;background:#0a0f16;border:1px solid var(--line);border-radius:8px;color:var(--muted)}}.guide-panel label{{display:block;margin:11px 0 5px;font-weight:650}}.guide-panel textarea{{width:100%;padding:11px;border-radius:8px;border:1px solid #40516d;background:#090d14;color:var(--text);font:inherit;resize:vertical}}.guide-chips{{display:flex;gap:7px;flex-wrap:wrap;margin:12px 0}}.guide-chip{{margin:0;padding:8px 10px;background:#242d39;color:var(--text);border:1px solid var(--line);font-weight:650}}.guide-messages{{display:flex;flex-direction:column;gap:9px;margin:12px 0;max-height:260px;overflow:auto}}.guide-message{{padding:10px;border:1px solid var(--line);border-radius:8px;background:#0a0f16;white-space:pre-wrap}}.guide-message.user{{background:#162022}}.guide-source{{display:inline-block;margin-bottom:5px;color:var(--muted);font-size:.85rem}}.guide-actions{{display:flex;gap:8px;flex-wrap:wrap}}.guide-actions button{{margin-top:10px}}.guide-evidence-body{{font-size:.92rem;color:var(--muted)}}.guide-evidence-body ul{{padding-left:18px}}
</style>
<script>{script}</script>
"""


def _assistant_script() -> str:
    return r"""
(function() {
  const ctx = __GUIDE_CONTEXT__;
  const csrf = "__CSRF__";
  const panel = document.getElementById("guide-panel");
  const toggle = document.getElementById("guide-toggle");
  const close = document.getElementById("guide-close");
  const mode = document.getElementById("guide-mode");
  const level = document.getElementById("guide-level");
  const model = document.getElementById("guide-model");
  const status = document.getElementById("guide-status");
  const input = document.getElementById("guide-input");
  const send = document.getElementById("guide-send");
  const stop = document.getElementById("guide-stop");
  const clear = document.getElementById("guide-clear");
  const copy = document.getElementById("guide-copy");
  const messages = document.getElementById("guide-messages");
  const evidence = document.getElementById("guide-evidence-body");
  let lastAnswer = "";
  let activeRequestId = "";
  mode.value = ctx.mode || "forge_guide";

  function addMessage(role, text, source) {
    const item = document.createElement("div");
    item.className = "guide-message" + (role === "You" ? " user" : "");
    const label = document.createElement("div");
    label.className = "guide-source";
    label.textContent = source ? role + " · " + source : role;
    item.appendChild(label);
    item.appendChild(document.createTextNode(text));
    messages.appendChild(item);
    messages.scrollTop = messages.scrollHeight;
  }

  function renderEvidence(items, inferred, warnings) {
    const list = document.createElement("ul");
    (items || []).forEach((item) => {
      const row = document.createElement("li");
      row.textContent = item.label + (item.detail ? ": " + item.detail : "");
      list.appendChild(row);
    });
    evidence.innerHTML = "";
    evidence.appendChild(list);
    if ((inferred || []).length) {
      const p = document.createElement("p");
      p.textContent = "Inferences: " + inferred.join("; ");
      evidence.appendChild(p);
    }
    if ((warnings || []).length) {
      const p = document.createElement("p");
      p.textContent = "Warnings: " + warnings.join("; ");
      evidence.appendChild(p);
    }
  }

  async function refreshStatus() {
    try {
      const response = await fetch("/api/ai/status", {cache: "no-store"});
      const data = await response.json();
      if (data.status) {
        if (!data.settings.enable_local_ai) {
          status.textContent = "Local AI disabled; deterministic guide ready";
        } else if (data.status.service_reachable && data.status.configured_model_available) {
          status.textContent = "Ollama ready: " + data.status.configured_model;
        } else if (data.status.service_reachable) {
          status.textContent = "Ollama reachable; configured model missing";
        } else {
          status.textContent = "Ollama unavailable; deterministic guide ready";
        }
      }
    } catch (error) {
      status.textContent = "Status unavailable; deterministic guide ready";
    }
  }

  async function ask(question) {
    const text = (question || input.value || "").trim();
    if (!text) return;
    activeRequestId = (crypto && crypto.randomUUID) ? crypto.randomUUID() : String(Date.now());
    addMessage("You", text);
    input.value = "";
    send.disabled = true;
    stop.disabled = false;
    try {
      const response = await fetch("/api/ai/chat", {
        method: "POST",
        headers: {"Content-Type": "application/json", "X-CSRF-Token": csrf},
        body: JSON.stringify({
          question: text,
          mode: mode.value,
          explanation_level: level.value,
          model: model.value,
          project_id: ctx.projectId || "cli-ui-forge",
          analysis_id: ctx.analysisId || null,
          request_id: activeRequestId
        })
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Guide request failed");
      lastAnswer = data.answer || "";
      addMessage("Local Guide", lastAnswer, data.response_source || "unknown");
      renderEvidence(data.evidence, data.inferred_statements, data.warnings);
    } catch (error) {
      addMessage("Local Guide", "Built-in deterministic explanation\n\n" + error.message, "error");
    } finally {
      send.disabled = false;
      stop.disabled = true;
      activeRequestId = "";
    }
  }

  toggle.addEventListener("click", () => { panel.hidden = !panel.hidden; if (!panel.hidden) refreshStatus(); });
  close.addEventListener("click", () => { panel.hidden = true; });
  send.addEventListener("click", () => ask(""));
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) ask("");
  });
  document.querySelectorAll(".guide-chip").forEach((chip) => {
    chip.addEventListener("click", () => ask(chip.getAttribute("data-question") || chip.textContent));
  });
  stop.addEventListener("click", async () => {
    if (!activeRequestId) return;
    await fetch("/api/ai/stop", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-CSRF-Token": csrf},
      body: JSON.stringify({request_id: activeRequestId})
    });
  });
  clear.addEventListener("click", async () => {
    messages.innerHTML = "";
    evidence.innerHTML = "";
    await fetch("/api/ai/history/" + encodeURIComponent(ctx.projectId || "cli-ui-forge"), {
      method: "DELETE",
      headers: {"X-CSRF-Token": csrf}
    });
  });
  copy.addEventListener("click", async () => {
    if (lastAnswer && navigator.clipboard) await navigator.clipboard.writeText(lastAnswer);
  });
  stop.disabled = true;
})();
"""


def _suggested_questions(mode: str, failed: bool = False) -> list[str]:
    if failed:
        return ["Why did this fail?", "What should I check next?", "Explain the exit code."]
    if mode == "analyzed_application":
        return [
            "What does this app do?",
            "Which fields are required?",
            "Show me a beginner example.",
            "Are there any dangerous options?",
        ]
    return [
        "How do I analyze a command?",
        "How do I create a desktop app?",
        "How do I use portable mode?",
    ]


def render_home(message: str = "") -> bytes:
    settings = load_ai_settings()
    status = ollama_status(settings)
    if settings.enable_local_ai and status.service_reachable:
        ai_status = "available" if status.configured_model_available else "model missing"
    else:
        ai_status = "deterministic guide ready"
    msg = f"<p class='warn'>{esc(message)}</p>" if message else ""
    body = f"""<h1>CLI UI Forge</h1>
<p>Enter an installed command, executable path, Python CLI file, or local project folder. The forge reads help metadata, builds a reviewable form, and creates a separate clickable desktop app only after approval.</p>{msg}
<div class='grid'><div class='mini'><strong>Local only</strong><p class='muted'>Binds to 127.0.0.1 and uses no cloud service.</p></div><div class='mini'><strong>Local Guide</strong><p class='muted'>Ollama status: {esc(ai_status)}. Default model: {esc(DEFAULT_MODEL)}.</p></div><div class='mini'><strong>Approval gates</strong><p class='muted'>Analyze → review → approve generation → preview every run.</p></div></div>
<p><a class='button secondary' href='/settings'>Local AI settings</a> <a class='button secondary' href='/brain'>Second Brain</a> <a class='button secondary' href='/discovery'>Repository Discovery</a> <a class='button secondary' href='/sources'>Skill Sources</a> <a class='button secondary' href='/import'>Import App</a> <a class='button secondary' href='/projects'>App Library</a></p>
<div class='mini'><strong>Find app candidates</strong><p>Would you like CLI UI Forge to look for local repositories and apps that could be turned into desktop applications?</p>
<form method='post' action='/discovery/opt-in'><input type='hidden' name='csrf' value='{esc(CSRF)}'>
<button name='choice' value='defaults'>Scan common project folders</button>
<button class='secondary' name='choice' value='choose'>Choose folders to scan</button>
<button class='secondary' name='choice' value='not_now'>Not now</button>
<button class='secondary' name='choice' value='never'>Never scan automatically</button></form></div>
<form method='post' action='/analyze'><input type='hidden' name='csrf' value='{esc(CSRF)}'>
<label for='target'><h2>What app needs a UI?</h2></label><input autofocus id='target' name='target' type='text' placeholder='Examples: nmap, ~/my-tool/cli.py, ~/Projects/my-cli' required>
<div class='row'><input id='ai' type='checkbox' name='use_ai' value='yes'{" checked" if settings.enable_local_ai and status.service_reachable else ""}><label for='ai'>Use local Ollama to improve detected fields</label></div>
<label for='model'>Ollama model</label><input id='model' name='model' type='text' value='{esc(settings.selected_model or DEFAULT_MODEL)}'>
<button>Analyze app</button></form>"""
    return page(body, guide_context={"mode": "forge_guide", "projectId": "cli-ui-forge"})


def render_import_app(message: str = "", source: str = "") -> bytes:
    msg = f"<p class='warn'>{esc(message)}</p>" if message else ""
    body = f"""<h1>Import App</h1>
<p class='muted'>Repo-to-App Studio parses the source first, runs deterministic Repo X-Ray analysis, creates a capability schema, and exports a runnable local app source bundle with a safe generated inspection command. Network clone, package installation, help probing, imported-code execution, desktop shortcuts, and host installation remain blocked until later explicit approval gates.</p>{msg}
<p><a class='button secondary' href='/'>Forge</a> <a class='button secondary' href='/projects'>App Library</a></p>
<form method='post' action='/import'><input type='hidden' name='csrf' value='{esc(CSRF)}'>
<label for='source'><h2>Source</h2></label>
<textarea autofocus id='source' name='source' placeholder='Examples:
https://github.com/owner/repository
~/Projects/my-cli
pipx install yt-dlp
npm install -g some-cli'>{esc(source)}</textarea>
<button>Analyze Import</button></form>
<div class='grid'>
<div class='mini'><strong>Safe intake</strong><p class='muted'>Installation commands are parsed as plans, not executed.</p></div>
<div class='mini'><strong>Repo X-Ray</strong><p class='muted'>Local files are inspected with static deterministic detectors.</p></div>
<div class='mini'><strong>Generated app</strong><p class='muted'>The source export is a runnable local app shell with captured stdout, stderr, and exit status for its safe generated inspection command.</p></div>
</div>"""
    return page(body, title="Import App", guide_context={"mode": "forge_guide", "projectId": "repo-to-app-studio"})


def render_projects() -> bytes:
    projects = get_studio().list_projects()
    row_items = []
    for project in projects:
        intake = cast(dict[str, Any], project.get("intake", {}))
        row_items.append(
            f"<tr><td><a href='/projects/{esc(project['project_id'])}'>{esc(project['name'])}</a></td><td>{esc(project['status'])}</td><td>{esc(intake.get('source_type', ''))}</td><td>{esc(project['updated_at'])}</td><td><code>{esc(project['project_id'])}</code></td></tr>"
        )
    rows = "".join(row_items)
    if not rows:
        rows = "<tr><td colspan='5' class='muted'>No imported apps yet.</td></tr>"
    body = f"""<h1>App Library</h1>
<p class='muted'>Imported sources and generated runnable exports are saved here with deterministic X-Ray reports, capability schemas, blueprints, build proof and audit trail.</p>
<p><a class='button secondary' href='/'>Forge</a> <a class='button secondary' href='/import'>Import App</a></p>
<table><thead><tr><th>App</th><th>Status</th><th>Source type</th><th>Updated</th><th>Project ID</th></tr></thead><tbody>{rows}</tbody></table>"""
    return page(body, title="App Library", guide_context={"mode": "forge_guide", "projectId": "repo-to-app-studio"})


def render_discovery(message: str = "", view: str = "") -> bytes:
    discovery = get_discovery()
    repos = discovery.list_repositories(include_ignored=view == "ignored", view=view)
    status = discovery.status()
    repo_rows = []
    for repo in repos:
        raw_score = repo.get("candidate_score")
        score = raw_score if isinstance(raw_score, dict) else {}
        raw_metadata = repo.get("metadata")
        metadata = raw_metadata if isinstance(raw_metadata, dict) else {}
        raw_languages = metadata.get("languages")
        languages = raw_languages if isinstance(raw_languages, dict) else {}
        raw_frameworks = metadata.get("frameworks")
        frameworks = raw_frameworks if isinstance(raw_frameworks, list) else []
        language_names = [str(item) for item in languages]
        framework_names = [str(item) for item in frameworks]
        repo_rows.append(
            f"<tr><td><a href='/discovery/{esc(repo['repo_id'])}'>{esc(repo['display_name'])}</a></td>"
            f"<td>{esc(score.get('label', 'Needs review'))}</td><td><code>{esc(repo['primary_path'])}</code></td>"
            f"<td>{esc(', '.join(language_names) or 'unknown')}</td><td>{esc(', '.join(framework_names) or 'unknown')}</td>"
            f"<td>{esc(repo.get('remote_identity') or 'local-only')}</td></tr>"
        )
    rows = "".join(repo_rows) or "<tr><td colspan='6' class='muted'>No repositories discovered yet.</td></tr>"
    msg = f"<p class='warn'>{esc(message)}</p>" if message else ""
    body = f"""<h1>Discovered Repositories</h1>{msg}
<p><a class='button secondary' href='/'>Forge</a> <a class='button secondary' href='/settings'>Scan Settings</a> <a class='button secondary' href='/sources'>Skill Sources</a> <a class='button secondary' href='/recipes'>Terminal Recipes</a></p>
<div class='grid'>
<div class='mini'><strong>Repositories</strong><p>{esc(status["repositories"])}</p></div>
<div class='mini'><strong>Worktrees</strong><p>{esc(status["worktrees"])}</p></div>
<div class='mini'><strong>Ignored</strong><p>{esc(status["ignored_repositories"])}</p></div>
<div class='mini'><strong>Scanner</strong><p>No code execution, no network, shell=False git commands only.</p></div>
</div>
<form method='post' action='/discovery/scan'><input type='hidden' name='csrf' value='{esc(CSRF)}'>
<label for='roots'>Choose folders to scan</label><textarea id='roots' name='roots' placeholder='One folder per line'></textarea>
<div class='row'><input id='use_defaults' name='use_defaults' type='checkbox' value='yes' checked><label for='use_defaults'>Use common project folders when no folder is entered</label></div>
<button>Scan</button></form>
<h2>Views</h2><p><a href='/discovery'>New</a> · <a href='/discovery?view=remote-linked'>Remote-linked</a> · <a href='/discovery?view=local-only'>Local-only</a> · <a href='/discovery?view=ignored'>Ignored</a></p>
<table><thead><tr><th>Name</th><th>App Candidate</th><th>Path</th><th>Languages</th><th>Frameworks</th><th>Remote</th></tr></thead><tbody>{rows}</tbody></table>"""
    return page(
        body, title="Repository Discovery", guide_context={"mode": "forge_guide", "projectId": "repository-discovery"}
    )


def render_repository_detail(repo_id: str, message: str = "") -> bytes:
    try:
        repo = get_discovery().get_repository(repo_id)
    except ValueError as exc:
        return page(f"<h1>Repository not found</h1><p class='bad'>{esc(exc)}</p>", title="Repository not found")
    raw_metadata = repo.get("metadata")
    metadata = raw_metadata if isinstance(raw_metadata, dict) else {}
    raw_score = repo.get("candidate_score")
    score = raw_score if isinstance(raw_score, dict) else {}
    raw_worktrees = repo.get("worktrees")
    worktrees = raw_worktrees if isinstance(raw_worktrees, list) else []
    raw_remotes = repo.get("remotes")
    remotes = raw_remotes if isinstance(raw_remotes, list) else []
    raw_intelligence = repo.get("intelligence")
    intelligence = raw_intelligence if isinstance(raw_intelligence, dict) else {}
    raw_why = score.get("why")
    why_items = raw_why if isinstance(raw_why, list) else []
    raw_warnings = score.get("warnings")
    warning_items = raw_warnings if isinstance(raw_warnings, list) else []
    why = "".join(f"<li>{esc(item)}</li>" for item in why_items)
    warnings = "".join(f"<li>{esc(item)}</li>" for item in warning_items)
    worktree_rows = "".join(
        f"<tr><td><code>{esc(item.get('path', ''))}</code></td><td>{esc(item.get('branch', ''))}</td><td>{esc(item.get('head', ''))}</td><td>{esc(item.get('dirty', False))}</td></tr>"
        for item in worktrees
        if isinstance(item, dict)
    )
    remote_rows = "".join(
        f"<tr><td>{esc(item.get('name', ''))}</td><td>{esc(item.get('host', ''))}</td><td>{esc(item.get('owner', ''))}/{esc(item.get('repo', ''))}</td><td>{esc(item.get('visibility', 'unknown'))}</td></tr>"
        for item in remotes
        if isinstance(item, dict)
    )
    blueprint_rows = ""
    raw_local = intelligence.get("local_evidence")
    local = raw_local if isinstance(raw_local, dict) else {}
    raw_blueprints = local.get("blueprints")
    blueprints = raw_blueprints if isinstance(raw_blueprints, list) else []
    for item in blueprints:
        if isinstance(item, dict):
            blueprint_rows += f"<div class='mini'><strong>{esc(item.get('name', ''))}</strong><p>{esc(item.get('description', ''))}</p><p class='muted'>{esc(item.get('expected_build_complexity', ''))} complexity</p></div>"
    msg = f"<p class='warn'>{esc(message)}</p>" if message else ""
    body = f"""<h1>{esc(repo["display_name"])}</h1>{msg}
<p><a class='button secondary' href='/discovery'>Discovery</a> <a class='button secondary' href='/projects'>App Library</a></p>
<div class='grid'>
<div class='mini'><strong>Candidate</strong><p>{esc(score.get("label", "Needs review"))} ({esc(score.get("score", 0))})</p></div>
<div class='mini'><strong>Path</strong><p><code>{esc(repo["primary_path"])}</code></p></div>
<div class='mini'><strong>Remote</strong><p>{esc(repo.get("remote_identity") or "local-only")}</p></div>
<div class='mini'><strong>Evidence</strong><p>Local metadata only until analysis or approved online lookup.</p></div>
</div>
<h2>Why</h2><ul>{why}</ul><h2>Warnings</h2><ul class='warn'>{warnings}</ul>
<form method='post' action='/discovery/{esc(repo_id)}/analyze'><input type='hidden' name='csrf' value='{esc(CSRF)}'><button>Analyze selected worktree</button></form>
<form method='post' action='/discovery/{esc(repo_id)}/research'><input type='hidden' name='csrf' value='{esc(CSRF)}'><input type='hidden' name='approve_online' value='yes'><button class='secondary'>Research online</button></form>
<form method='post' action='/discovery/{esc(repo_id)}/ignore'><input type='hidden' name='csrf' value='{esc(CSRF)}'><button class='secondary'>Never suggest this repo</button></form>
<form method='post' action='/import'><input type='hidden' name='csrf' value='{esc(CSRF)}'><input type='hidden' name='source' value='{esc(repo["primary_path"])}'><button class='secondary'>Create app from this repository</button></form>
<h2>Worktrees</h2><table><thead><tr><th>Path</th><th>Branch</th><th>HEAD</th><th>Dirty</th></tr></thead><tbody>{worktree_rows}</tbody></table>
<h2>Remotes</h2><table><thead><tr><th>Name</th><th>Host</th><th>Repository</th><th>Visibility</th></tr></thead><tbody>{remote_rows}</tbody></table>
<h2>Inventory</h2><pre>{esc(json.dumps(metadata, indent=2, sort_keys=True))}</pre>
<h2>App Blueprints</h2><div class='grid'>{blueprint_rows or "<div class='mini muted'>Analyze this repository to generate blueprint proposals.</div>"}</div>
<h2>Intelligence Packet</h2><pre>{esc(json.dumps(intelligence, indent=2, sort_keys=True))}</pre>"""
    return page(body, title=str(repo["display_name"]), guide_context={"mode": "forge_guide", "projectId": repo_id})


def render_sources(message: str = "") -> bytes:
    sources = get_discovery().list_skill_sources()
    rows = "".join(
        f"<tr><td><a href='/sources/{esc(item['source_id'])}'>{esc(item['name'])}</a></td><td>{esc(item['source_type'])}</td><td>{esc(item['state'])}</td><td>{esc('enabled' if item['enabled'] else 'disabled')}</td><td>{esc(item['trust_level'])}</td></tr>"
        for item in sources
    )
    rows = rows or "<tr><td colspan='5' class='muted'>No sources registered yet.</td></tr>"
    msg = f"<p class='warn'>{esc(message)}</p>" if message else ""
    body = f"""<h1>Skill Sources</h1>{msg}
<p><a class='button secondary' href='/discovery'>Repository Discovery</a> <a class='button secondary' href='/recipes'>Terminal Recipes</a></p>
<form method='post' action='/sources'><input type='hidden' name='csrf' value='{esc(CSRF)}'>
<label for='locator'>URL, path, app, executable, API file, or documentation</label><input id='locator' name='locator' type='text' required>
<label for='source_type'>Source type</label><select id='source_type' name='source_type'><option value=''>Auto detect</option><option>AGENT_SKILL</option><option>DOCUMENTATION</option><option>REFERENCE_ONLY</option><option>CODE_REFERENCE</option><option>EXECUTABLE</option><option>API_DEFINITION</option><option>MCP_SERVER</option></select>
<label for='name'>Name</label><input id='name' name='name' type='text'>
<button>Add source</button></form>
<table><thead><tr><th>Name</th><th>Type</th><th>State</th><th>Enabled</th><th>Trust</th></tr></thead><tbody>{rows}</tbody></table>"""
    return page(body, title="Skill Sources", guide_context={"mode": "forge_guide", "projectId": "skill-sources"})


def render_source_detail(source_id: str, message: str = "") -> bytes:
    try:
        source = get_discovery().get_skill_source(source_id)
    except ValueError as exc:
        return page(f"<h1>Source not found</h1><p class='bad'>{esc(exc)}</p>", title="Source not found")
    msg = f"<p class='warn'>{esc(message)}</p>" if message else ""
    body = f"""<h1>{esc(source["name"])}</h1>{msg}
<p><a class='button secondary' href='/sources'>Skill Sources</a></p>
<div class='grid'>
<div class='mini'><strong>Type</strong><p>{esc(source["source_type"])}</p></div>
<div class='mini'><strong>State</strong><p>{esc(source["state"])}</p></div>
<div class='mini'><strong>Trust</strong><p>{esc(source["trust_level"])}</p></div>
<div class='mini'><strong>Enabled</strong><p>{esc(source["enabled"])}</p></div>
<div class='mini'><strong>Pinned commit</strong><p><code>{esc(source.get("pinned_commit", "") or "none")}</code></p></div>
<div class='mini'><strong>Checksum</strong><p><code>{esc(source.get("checksum", "") or "none")}</code></p></div>
</div>
<form method='post' action='/sources/{esc(source_id)}/inspect'><input type='hidden' name='csrf' value='{esc(CSRF)}'><input type='hidden' name='approve_online' value='yes'><button>Inspect metadata</button></form>
<form method='post' action='/sources/{esc(source_id)}/quarantine'><input type='hidden' name='csrf' value='{esc(CSRF)}'><input type='hidden' name='approve_download' value='yes'><button class='secondary'>Quarantine approved copy</button></form>
<form method='post' action='/sources/{esc(source_id)}/approve'><input type='hidden' name='csrf' value='{esc(CSRF)}'><button class='secondary'>Approve retrieval only</button></form>
<form method='post' action='/sources/{esc(source_id)}/enable'><input type='hidden' name='csrf' value='{esc(CSRF)}'><button class='secondary'>Enable retrieval</button></form>
<form method='post' action='/sources/{esc(source_id)}/disable'><input type='hidden' name='csrf' value='{esc(CSRF)}'><button class='secondary'>Disable</button></form>
<form method='post' action='/sources/{esc(source_id)}/update-check'><input type='hidden' name='csrf' value='{esc(CSRF)}'><input type='hidden' name='approve_online' value='yes'><button class='secondary'>Check updates</button></form>
<form method='post' action='/sources/{esc(source_id)}/rollback'><input type='hidden' name='csrf' value='{esc(CSRF)}'><button class='secondary'>Rollback info</button></form>
<h2>Details</h2><pre>{esc(json.dumps(source, indent=2, sort_keys=True))}</pre>"""
    return page(body, title=str(source["name"]), guide_context={"mode": "forge_guide", "projectId": "skill-sources"})


def render_recipes(message: str = "") -> bytes:
    recipes = get_discovery().list_terminal_recipes()
    rows = "".join(
        f"<tr><td><a href='/recipes/{esc(item['recipe_id'])}'>{esc(item['recipe_id'])}</a></td><td>{esc(item['risk_level'])}</td><td><code>{esc(item['command_text'])}</code></td></tr>"
        for item in recipes
    )
    rows = rows or "<tr><td colspan='3' class='muted'>No terminal recipes saved yet.</td></tr>"
    msg = f"<p class='warn'>{esc(message)}</p>" if message else ""
    body = f"""<h1>Terminal Recipes</h1>{msg}
<p><a class='button secondary' href='/sources'>Skill Sources</a></p>
<form method='post' action='/recipes'><input type='hidden' name='csrf' value='{esc(CSRF)}'>
<label for='command_text'>Command</label><input id='command_text' name='command_text' type='text' placeholder='pipx install tool' required>
<button>Save as data</button></form>
<table><thead><tr><th>ID</th><th>Risk</th><th>Command</th></tr></thead><tbody>{rows}</tbody></table>"""
    return page(body, title="Terminal Recipes", guide_context={"mode": "forge_guide", "projectId": "terminal-recipes"})


def render_recipe_detail(recipe_id: str) -> bytes:
    try:
        recipe = get_discovery().get_terminal_recipe(recipe_id)
    except ValueError as exc:
        return page(f"<h1>Recipe not found</h1><p class='bad'>{esc(exc)}</p>", title="Recipe not found")
    body = f"""<h1>Terminal Recipe</h1><p><a class='button secondary' href='/recipes'>Terminal Recipes</a></p>
<div class='grid'><div class='mini'><strong>Risk</strong><p>{esc(recipe["risk_level"])}</p></div><div class='mini'><strong>State</strong><p>{esc(recipe["state"])}</p></div><div class='mini'><strong>Execution</strong><p>Not allowed by saving.</p></div></div>
<pre>{esc(json.dumps(recipe, indent=2, sort_keys=True))}</pre>"""
    return page(body, title="Terminal Recipe", guide_context={"mode": "forge_guide", "projectId": "terminal-recipes"})


def render_project_detail(project_id: str) -> bytes:
    try:
        project = get_studio().get_project(project_id)
    except ValueError as exc:
        return page(f"<h1>Project not found</h1><p class='bad'>{esc(exc)}</p>", title="Project not found")
    intake = cast(dict[str, Any], project["intake"])
    xray = cast(dict[str, Any], project["xray"])
    schema = cast(dict[str, Any], project["capability_schema"])
    build_report = cast(dict[str, Any], project["build_report"])
    commands = [item for item in schema.get("commands", []) if isinstance(item, dict)]
    command_items = []
    for command in commands:
        base_command = [str(item) for item in command.get("base_command", []) if isinstance(item, str)]
        command_items.append(
            f"<tr><td>{esc(command.get('name', ''))}</td><td>{esc(len(command.get('arguments', [])))}</td><td>{esc(command.get('destructive', False))}</td><td><pre>{esc(shlex.join(base_command))}</pre></td></tr>"
        )
    command_rows = "".join(command_items)
    if not command_rows:
        command_rows = "<tr><td colspan='4' class='muted'>No executable bindings have been approved yet.</td></tr>"
    blueprints = [item for item in cast(list[Any], project["blueprints"]) if isinstance(item, dict)]
    blueprint_rows = "".join(
        f"<div class='mini'><strong>{esc(item.get('name', ''))}</strong><p>{esc(item.get('description', ''))}</p><p class='muted'>{esc(item.get('expected_build_complexity', ''))} complexity</p></div>"
        for item in blueprints
    )
    audit_items = [item for item in cast(list[Any], project.get("audit", [])) if isinstance(item, dict)]
    audit_rows = "".join(
        f"<tr><td>{esc(item.get('created_at', ''))}</td><td>{esc(item.get('event_type', ''))}</td><td><pre>{esc(json.dumps(item.get('payload', {}), sort_keys=True))}</pre></td></tr>"
        for item in audit_items
    )
    if not audit_rows:
        audit_rows = "<tr><td colspan='3' class='muted'>No audit events recorded.</td></tr>"
    test_items = [item for item in build_report.get("tests", []) if isinstance(item, dict)]
    tests = "".join(
        f"<li>{esc(item.get('name', 'test'))}: {esc('passed' if item.get('passed') else 'failed')}</li>"
        for item in test_items
    )
    body = f"""<h1>{esc(project["name"])}</h1>
<p><a class='button secondary' href='/projects'>App Library</a> <a class='button secondary' href='/import'>Import Another</a></p>
<div class='grid'>
<div class='mini'><strong>Status</strong><p>{esc(project["status"])}</p></div>
<div class='mini'><strong>Source type</strong><p>{esc(intake.get("source_type", ""))}</p></div>
<div class='mini'><strong>Fingerprint</strong><p><code>{esc(intake.get("source_fingerprint", ""))}</code></p></div>
<div class='mini'><strong>Generated source</strong><p><code>{esc(project["generated_source_dir"])}</code></p></div>
</div>
<h2>Commands</h2><table><thead><tr><th>Name</th><th>Inputs</th><th>Destructive</th><th>Preview binding</th></tr></thead><tbody>{command_rows}</tbody></table>
<h2>Blueprints</h2><div class='grid'>{blueprint_rows}</div>
<h2>Build Proof</h2><ul>{tests}</ul><pre>{esc(json.dumps(build_report, indent=2, sort_keys=True))}</pre>
<h2>Repo X-Ray</h2><pre>{esc(json.dumps(xray, indent=2, sort_keys=True))}</pre>
<h2>Capability Schema</h2><pre>{esc(json.dumps(schema, indent=2, sort_keys=True))}</pre>
<h2>Audit</h2><table><thead><tr><th>Created</th><th>Event</th><th>Payload</th></tr></thead><tbody>{audit_rows}</tbody></table>"""
    return page(body, title=str(project["name"]), guide_context={"mode": "forge_guide", "projectId": project_id})


def render_brain_overview() -> bytes:
    brain = get_brain()
    registry = get_skill_registry()
    registry.register_builtins()
    status = brain.status()
    body = f"""<h1>Second Brain</h1>
<p class='muted'>Evidence-backed memory, retrieval, reusable skills, and evaluation-gated learning. The brain records evidence and proposes improvements; it does not modify source, execute skill scripts, train model weights, or promote model output by itself.</p>
<p><a class='button secondary' href='/'>Forge</a> <a class='button secondary' href='/brain/search'>Memory search</a> <a class='button secondary' href='/brain/timeline'>Timeline</a> <a class='button secondary' href='/brain/patterns'>Learned patterns</a> <a class='button secondary' href='/brain/skills'>Skills</a> <a class='button secondary' href='/brain/candidates'>Improvement candidates</a> <a class='button secondary' href='/brain/feedback'>Feedback</a> <a class='button secondary' href='/brain/controls'>Memory controls</a></p>
<div class='grid'>
<div class='mini'><strong>Events</strong><p>{status.events}</p></div>
<div class='mini'><strong>Episodes</strong><p>{status.episodes}</p></div>
<div class='mini'><strong>Confirmed successes</strong><p>{status.confirmed_successes}</p></div>
<div class='mini'><strong>Failures</strong><p>{status.failures}</p></div>
<div class='mini'><strong>Active memories</strong><p>{status.active_semantic_memories}</p></div>
<div class='mini'><strong>Candidate lessons</strong><p>{status.candidate_lessons}</p></div>
<div class='mini'><strong>Active skills</strong><p>{status.active_skills}</p></div>
<div class='mini'><strong>Quarantined</strong><p>{status.quarantined_items}</p></div>
<div class='mini'><strong>Evaluation</strong><p>{esc(status.last_successful_evaluation or "none yet")}</p></div>
<div class='mini'><strong>Storage</strong><p>{status.memory_size_bytes} bytes</p></div>
<div class='mini'><strong>FTS5</strong><p>{"available" if status.fts5_available else "unavailable"}</p></div>
<div class='mini'><strong>Embedding status</strong><p>{esc(status.embedding_backend)}</p></div>
<div class='mini'><strong>Last snapshot</strong><p>{esc(status.last_snapshot or "none")}</p></div>
<div class='mini'><strong>Integrity</strong><p>{esc(status.database_integrity)}</p></div>
</div>"""
    return page(body, title="Second Brain", guide_context={"mode": "forge_guide", "projectId": "cli-ui-forge"})


def render_brain_search() -> bytes:
    body = f"""<h1>Memory search</h1>
<p><a class='button secondary' href='/brain'>Overview</a></p>
<form method='post' action='/brain/search'><input type='hidden' name='csrf' value='{esc(CSRF)}'>
<label for='query'>Keyword query</label><input id='query' name='query' type='text' required>
<label for='project_id'>Project filter</label><input id='project_id' name='project_id' type='text' value='cli-ui-forge'>
<label for='trust_level'>Trust level</label><select id='trust_level' name='trust_level'><option value=''>Any</option><option>system_verified</option><option>test_verified</option><option>user_confirmed</option><option>deterministically_observed</option><option>model_inferred</option><option>third_party_research</option><option>untrusted_application_content</option><option>quarantined</option><option>rejected</option></select>
<button>Search</button></form>"""
    return page(body, title="Memory search", guide_context={"mode": "forge_guide", "projectId": "cli-ui-forge"})


def render_brain_search_results(form: dict[str, list[str]]) -> bytes:
    query = form.get("query", [""])[0][:1000]
    project_id = form.get("project_id", [""])[0][:160]
    trust_level = form.get("trust_level", [""])[0][:80]
    results = HybridRetriever(get_brain()).search(
        RetrievalRequest(query=query, project_id=project_id, trust_level=trust_level, limit=25)
    )
    rows = "".join(
        f"<tr><td>{esc(item.item_type)}</td><td>{esc(item.title)}</td><td>{esc(item.trust_level)}</td><td><pre>{esc(item.snippet)}</pre></td></tr>"
        for item in results
    )
    body = f"""<h1>Memory search</h1><p><a class='button secondary' href='/brain/search'>Search again</a></p>
<p class='muted'>{len(results)} result(s) for <code>{esc(query)}</code>.</p>
<table><thead><tr><th>Type</th><th>Title</th><th>Trust</th><th>Evidence</th></tr></thead><tbody>{rows}</tbody></table>"""
    return page(
        body, title="Memory search", guide_context={"mode": "forge_guide", "projectId": project_id or "cli-ui-forge"}
    )


def render_brain_timeline() -> bytes:
    brain = get_brain()
    events = brain.list_events(limit=100)
    episodes = brain.list_episodes(limit=100)
    event_rows = "".join(
        f"<tr><td>{esc(item['created_at'])}</td><td>{esc(item['event_type'])}</td><td>{esc(item['application_id'])}</td><td>{esc(item['trust_level'])}</td><td><pre>{esc(json.dumps(item['payload'], sort_keys=True)[:800])}</pre></td></tr>"
        for item in events
    )
    episode_rows = "".join(
        f"<tr><td>{esc(item['updated_at'])}</td><td>{esc(item['application_id'])}</td><td>{esc(item['framework'])}</td><td>{esc(item['outcome'])}</td><td>{esc(item['confirmation_status'])}</td><td>{esc(item['summary'])}</td></tr>"
        for item in episodes
    )
    body = f"""<h1>Experience timeline</h1><p><a class='button secondary' href='/brain'>Overview</a></p>
<h2>Episodes</h2><table><thead><tr><th>Updated</th><th>Application</th><th>Framework</th><th>Outcome</th><th>Confirmation</th><th>Summary</th></tr></thead><tbody>{episode_rows}</tbody></table>
<h2>Events</h2><table><thead><tr><th>Created</th><th>Event</th><th>Application</th><th>Trust</th><th>Evidence</th></tr></thead><tbody>{event_rows}</tbody></table>"""
    return page(body, title="Experience timeline", guide_context={"mode": "forge_guide", "projectId": "cli-ui-forge"})


def render_brain_patterns() -> bytes:
    facts = get_brain().list_facts(limit=100)
    rows = "".join(
        f"<tr><td>{esc(item['statement'])}</td><td>{esc(item['confidence'])}</td><td>{esc(item['status'])}</td><td>{esc(item['version'])}</td><td>{esc(item['framework'] or 'any')}</td><td>{esc(', '.join(item['supporting_episode_ids']))}</td><td><pre>{esc(json.dumps(item['last_evaluation'], sort_keys=True))}</pre></td></tr>"
        for item in facts
    )
    body = f"""<h1>Learned patterns</h1><p><a class='button secondary' href='/brain'>Overview</a></p>
<p class='muted'>Semantic memories stay evidence-backed, versioned, and scoped. Rejected or quarantined memories remain traceable but are excluded from normal retrieval.</p>
<table><thead><tr><th>Statement</th><th>Confidence</th><th>Status</th><th>Version</th><th>Framework</th><th>Evidence</th><th>Last evaluation</th></tr></thead><tbody>{rows}</tbody></table>"""
    return page(body, title="Learned patterns", guide_context={"mode": "forge_guide", "projectId": "cli-ui-forge"})


def render_brain_skills() -> bytes:
    registry = get_skill_registry()
    skills = registry.register_builtins()
    rows = "".join(
        f"<tr><td><a href='/brain/skills/{esc(skill.skill_id)}'>{esc(skill.skill_id)}</a></td><td>{esc(skill.status)}</td><td>{esc('enabled' if skill.enabled else 'disabled')}</td><td>{esc(skill.trust_level)}</td><td>{esc(skill.license)}</td><td>{esc(', '.join(skill.supported_frameworks) or 'general')}</td></tr>"
        for skill in skills
    )
    body = f"""<h1>Skills</h1><p><a class='button secondary' href='/brain'>Overview</a></p>
<table><thead><tr><th>Skill</th><th>Status</th><th>Enabled</th><th>Trust</th><th>License</th><th>Frameworks</th></tr></thead><tbody>{rows}</tbody></table>"""
    return page(body, title="Skills", guide_context={"mode": "forge_guide", "projectId": "cli-ui-forge"})


def render_brain_skill_detail(skill_id: str, message: str = "") -> bytes:
    registry = get_skill_registry()
    registry.register_builtins()
    try:
        skill = registry.load_skill(skill_id)
    except ValueError as exc:
        return page(f"<h1>Skill not found</h1><p class='bad'>{esc(exc)}</p>", title="Skill not found")
    msg = f"<p class='warn'>{esc(message)}</p>" if message else ""
    form_action = "disable" if skill.enabled else "enable"
    form_label = "Disable skill" if skill.enabled else "Enable skill"
    body = f"""<h1>{esc(skill.skill_id)}</h1>{msg}<p><a class='button secondary' href='/brain/skills'>Skills</a></p>
<div class='grid'>
<div class='mini'><strong>Version</strong><p>{esc(skill.version)}</p></div>
<div class='mini'><strong>Status</strong><p>{esc(skill.status)}</p></div>
<div class='mini'><strong>Enabled</strong><p>{esc(skill.enabled)}</p></div>
<div class='mini'><strong>Trust</strong><p>{esc(skill.trust_level)}</p></div>
<div class='mini'><strong>License</strong><p>{esc(skill.license)}</p></div>
<div class='mini'><strong>Content hash</strong><p><code>{esc(skill.content_hash)}</code></p></div>
</div>
<h2>Description</h2><p>{esc(skill.description)}</p>
<h2>Permissions</h2><pre>{esc(json.dumps(skill.permissions, indent=2))}</pre>
<h2>Frameworks</h2><pre>{esc(json.dumps(skill.supported_frameworks, indent=2))}</pre>
<form method='post' action='/brain/skills/{esc(skill.skill_id)}/{form_action}'><input type='hidden' name='csrf' value='{esc(CSRF)}'><button>{form_label}</button></form>"""
    return page(body, title=skill.skill_id, guide_context={"mode": "forge_guide", "projectId": "cli-ui-forge"})


def render_brain_candidates(message: str = "") -> bytes:
    candidates = get_brain().list_candidates()
    rows = "".join(
        f"<tr><td>{esc(item['candidate_id'])}</td><td>{esc(item['title'])}</td><td>{esc(item['status'])}</td><td>{esc(item['confidence'])}</td><td>{esc(item['statement'])}</td><td><form method='post' action='/brain/candidates/{esc(item['candidate_id'])}/evaluate'><input type='hidden' name='csrf' value='{esc(CSRF)}'><button class='secondary'>Evaluate</button></form><form method='post' action='/brain/candidates/{esc(item['candidate_id'])}/approve'><input type='hidden' name='csrf' value='{esc(CSRF)}'><button class='secondary'>Approve</button></form><form method='post' action='/brain/candidates/{esc(item['candidate_id'])}/reject'><input type='hidden' name='csrf' value='{esc(CSRF)}'><button class='secondary'>Reject</button></form><form method='post' action='/brain/candidates/{esc(item['candidate_id'])}/quarantine'><input type='hidden' name='csrf' value='{esc(CSRF)}'><button class='secondary'>Quarantine</button></form></td></tr>"
        for item in candidates
    )
    msg = f"<p class='warn'>{esc(message)}</p>" if message else ""
    body = f"""<h1>Improvement candidates</h1>{msg}<p><a class='button secondary' href='/brain'>Overview</a></p>
<p class='muted'>Candidates are proposed changes. They require evaluation and review before promotion.</p>
<table><thead><tr><th>ID</th><th>Title</th><th>Status</th><th>Confidence</th><th>Statement</th><th>Review</th></tr></thead><tbody>{rows}</tbody></table>"""
    return page(
        body, title="Improvement candidates", guide_context={"mode": "forge_guide", "projectId": "cli-ui-forge"}
    )


def render_brain_feedback(message: str = "") -> bytes:
    feedback = get_brain().list_feedback(limit=100)
    rows = "".join(
        f"<tr><td>{esc(item['created_at'])}</td><td>{esc(item['feedback_type'])}</td><td>{esc(item['target_type'])}</td><td>{esc(item['target_id'])}</td><td>{esc(item['rating'])}</td><td><pre>{esc(json.dumps(item['payload'], sort_keys=True))}</pre></td></tr>"
        for item in feedback
    )
    msg = f"<p class='warn'>{esc(message)}</p>" if message else ""
    body = f"""<h1>Feedback</h1>{msg}<p><a class='button secondary' href='/brain'>Overview</a></p>
<form method='post' action='/brain/feedback'><input type='hidden' name='csrf' value='{esc(CSRF)}'>
<label for='feedback_type'>Feedback type</label><select id='feedback_type' name='feedback_type'><option>helpful</option><option>not_helpful</option><option>correct</option><option>incorrect</option><option>generated_app_worked</option><option>generated_app_failed</option><option>field_type_corrected</option><option>flag_missing</option><option>flag_invented</option><option>ui_confusing</option><option>repair_successful</option><option>skill_recommendation_accepted</option><option>skill_recommendation_rejected</option></select>
<label for='target_type'>Target type</label><input id='target_type' name='target_type' type='text' value='episode'>
<label for='target_id'>Target ID</label><input id='target_id' name='target_id' type='text' required>
<label for='rating'>Rating</label><input id='rating' name='rating' type='text' required>
<label for='project_id'>Project</label><input id='project_id' name='project_id' type='text' value='cli-ui-forge'>
<button>Record feedback</button></form>
<h2>Recorded feedback</h2><table><thead><tr><th>Created</th><th>Type</th><th>Target</th><th>ID</th><th>Rating</th><th>Payload</th></tr></thead><tbody>{rows}</tbody></table>"""
    return page(body, title="Feedback", guide_context={"mode": "forge_guide", "projectId": "cli-ui-forge"})


def render_brain_controls(message: str = "") -> bytes:
    brain = get_brain()
    status = brain.status()
    snapshots = brain.list_snapshots(limit=25)
    rows = "".join(
        f"<tr><td>{esc(item['snapshot_id'])}</td><td>{esc(item['project_id'])}</td><td>{esc(item['schema_version'])}</td><td>{esc(item['created_at'])}</td></tr>"
        for item in snapshots
    )
    msg = f"<p class='warn'>{esc(message)}</p>" if message else ""
    body = f"""<h1>Memory controls</h1>{msg}<p><a class='button secondary' href='/brain'>Overview</a></p>
<div class='grid'>
<div class='mini'><strong>Schema</strong><p>{status.schema_version}</p></div>
<div class='mini'><strong>Integrity</strong><p>{esc(status.database_integrity)}</p></div>
<div class='mini'><strong>FTS5</strong><p>{esc(status.fts5_available)}</p></div>
<div class='mini'><strong>Embeddings</strong><p>{esc(status.embedding_backend)}</p></div>
</div>
<h2>Snapshot</h2><form method='post' action='/brain/controls/snapshot'><input type='hidden' name='csrf' value='{esc(CSRF)}'><input name='reason' type='text' value='manual'><button>Create snapshot</button></form>
<h2>Restore</h2><form method='post' action='/brain/controls/restore'><input type='hidden' name='csrf' value='{esc(CSRF)}'><input name='snapshot_id' type='text' placeholder='snapshot id'><button>Restore snapshot</button></form>
<h2>Export</h2><form method='post' action='/brain/controls/export'><input type='hidden' name='csrf' value='{esc(CSRF)}'><input name='project_id' type='text' placeholder='project id or blank for all'><button>Export JSON</button></form>
<h2>Import</h2><form method='post' action='/brain/controls/import'><input type='hidden' name='csrf' value='{esc(CSRF)}'><input name='payload' type='text' placeholder='brain export JSON'><button>Import JSON</button></form>
<h2>Rebuild</h2><form method='post' action='/brain/controls/rebuild-fts'><input type='hidden' name='csrf' value='{esc(CSRF)}'><input name='project_id' type='text' placeholder='project id or blank for all'><button>Rebuild FTS index</button></form><form method='post' action='/brain/controls/rebuild-embeddings'><input type='hidden' name='csrf' value='{esc(CSRF)}'><button class='secondary'>Rebuild embeddings</button></form><form method='post' action='/brain/controls/disable-semantic'><input type='hidden' name='csrf' value='{esc(CSRF)}'><button class='secondary'>Disable semantic retrieval</button></form>
<h2>Delete</h2><form method='post' action='/brain/controls/delete-project'><input type='hidden' name='csrf' value='{esc(CSRF)}'><input name='project_id' type='text' placeholder='project id'><input name='confirm' type='text' placeholder='DELETE'><button>Delete project memory</button></form>
<h2>Tombstone</h2><form method='post' action='/brain/controls/tombstone'><input type='hidden' name='csrf' value='{esc(CSRF)}'><input name='target_type' type='text' placeholder='fact'><input name='target_id' type='text' placeholder='target id'><input name='reason' type='text' placeholder='reason'><button>Tombstone memory</button></form>
<h2>Snapshots</h2><table><thead><tr><th>ID</th><th>Project</th><th>Schema</th><th>Created</th></tr></thead><tbody>{rows}</tbody></table>"""
    return page(body, title="Memory controls", guide_context={"mode": "forge_guide", "projectId": "cli-ui-forge"})


def render_analysis(item: Analysis) -> bytes:
    settings = load_ai_settings()
    rows = "".join(
        f"<tr><td>{esc(field.name)}</td><td>{esc(', '.join(field.flags) or 'positional/raw')}</td><td>{esc(field.kind)}</td><td>{esc(field.description)}</td></tr>"
        for field in item.fields
    )
    warnings = "".join(f"<li>{esc(w)}</li>" for w in item.warnings)
    body = f"""<h1>Review analysis</h1>
<div class='grid'><div class='mini'><strong>App</strong><p>{esc(item.display_name)}</p></div><div class='mini'><strong>Framework</strong><p>{esc(item.framework)}</p></div><div class='mini'><strong>AI used</strong><p>{"Yes" if item.ai_used else "No"}</p></div></div>
<h2>Resolved command</h2><pre>{esc(shlex.join(item.base_command))}</pre>
<p><strong>Working directory:</strong> {esc(item.working_directory or "default")}</p>
<p><strong>License check:</strong> {esc(item.license_summary)}</p>
<h2>Detected fields</h2><table><thead><tr><th>Name</th><th>Flag</th><th>Type</th><th>Description</th></tr></thead><tbody>{rows}</tbody></table>
<h2>Safety notes</h2><ul class='warn'>{warnings}</ul>
<details><summary>Captured help output</summary><pre>{esc(item.help_text)}</pre></details>
<form method='post' action='/generate'><input type='hidden' name='csrf' value='{esc(CSRF)}'><input type='hidden' name='analysis_id' value='{esc(item.analysis_id)}'>
<div class='row'><input required id='approve' type='checkbox' name='approve' value='yes'><label for='approve'>I reviewed this command and approve generating the app</label></div>
<div class='row'><input id='guide_enabled' type='checkbox' name='guide_enabled' value='yes'{" checked" if settings.enable_generated_app_assistant else ""}><label for='guide_enabled'>Guide enabled packaging mode</label></div>
<button>Create desktop app</button></form><p><a href='/'>Start over</a></p>"""
    return page(
        body,
        guide_context={"mode": "analyzed_application", "projectId": item.analysis_id, "analysisId": item.analysis_id},
    )


def render_settings(message: str = "") -> bytes:
    settings = load_ai_settings()
    status = ollama_status(settings)
    options = list(dict.fromkeys([settings.selected_model, *status.installed_models, *RECOMMENDED_MODELS]))
    model_options = "".join(
        f"<option value='{esc(model)}'{' selected' if model == settings.selected_model else ''}>{esc(model)}</option>"
        for model in options
    )
    model_status = "available" if status.configured_model_available else "missing"
    external_note = (
        ""
        if is_loopback_url(settings.ollama_base_url)
        else "<p class='warn'>This URL is not loopback and requires explicit approval.</p>"
    )
    msg = f"<p class='warn'>{esc(message)}</p>" if message else ""
    body = f"""<h1>Local AI settings</h1>{msg}
<div class='grid'><div class='mini'><strong>Ollama executable</strong><p>{"found" if status.executable_exists else "not found"}</p></div><div class='mini'><strong>Ollama service</strong><p>{"reachable" if status.service_reachable else "not reachable"}</p></div><div class='mini'><strong>Configured model</strong><p>{esc(settings.selected_model)} ({model_status})</p></div></div>
<p class='muted'>CLI UI Forge still works without the AI guide. Install the optional model to receive natural-language explanations.</p>
<pre>ollama pull {esc(DEFAULT_MODEL)}</pre>{external_note}
<form method='post' action='/settings'><input type='hidden' name='csrf' value='{esc(CSRF)}'>
<div class='row'><input id='enable_local_ai' type='checkbox' name='enable_local_ai' value='yes'{" checked" if settings.enable_local_ai else ""}><label for='enable_local_ai'>Enable local AI</label></div>
<label for='ollama_base_url'>Ollama base URL</label><input id='ollama_base_url' name='ollama_base_url' type='text' value='{esc(settings.ollama_base_url)}'>
<div class='row'><input id='allow_external_ollama_url' type='checkbox' name='allow_external_ollama_url' value='yes'{" checked" if settings.allow_external_ollama_url else ""}><label for='allow_external_ollama_url'>Explicitly approve a non-loopback Ollama URL</label></div>
<label for='selected_model'>Selected model</label><select id='selected_model' name='selected_model'>{model_options}</select>
<label for='request_timeout'>Request timeout seconds</label><input id='request_timeout' name='request_timeout' type='number' min='1' max='300' value='{esc(settings.request_timeout)}'>
<label for='max_response_tokens'>Maximum response tokens</label><input id='max_response_tokens' name='max_response_tokens' type='number' min='64' max='4096' value='{esc(settings.max_response_tokens)}'>
<label for='explanation_level'>Explanation level</label><select id='explanation_level' name='explanation_level'>
<option value='beginner'{" selected" if settings.explanation_level == "beginner" else ""}>Beginner</option>
<option value='standard'{" selected" if settings.explanation_level == "standard" else ""}>Standard</option>
<option value='technical'{" selected" if settings.explanation_level == "technical" else ""}>Technical</option>
</select>
<div class='row'><input id='save_assistant_history' type='checkbox' name='save_assistant_history' value='yes'{" checked" if settings.save_assistant_history else ""}><label for='save_assistant_history'>Save assistant history</label></div>
<div class='row'><input id='include_command_output' type='checkbox' name='include_command_output' value='yes'{" checked" if settings.include_command_output else ""}><label for='include_command_output'>Include command output in context</label></div>
<div class='row'><input id='include_readme_files' type='checkbox' name='include_readme_files' value='yes'{" checked" if settings.include_readme_files else ""}><label for='include_readme_files'>Include local README and docs files</label></div>
<div class='row'><input id='include_schema_evidence' type='checkbox' name='include_schema_evidence' value='yes'{" checked" if settings.include_schema_evidence else ""}><label for='include_schema_evidence'>Include schema evidence</label></div>
<div class='row'><input id='enable_generated_app_assistant' type='checkbox' name='enable_generated_app_assistant' value='yes'{" checked" if settings.enable_generated_app_assistant else ""}><label for='enable_generated_app_assistant'>Enable generated-app assistant</label></div>
<div class='row'><input id='prefer_deterministic_simple' type='checkbox' name='prefer_deterministic_simple' value='yes'{" checked" if settings.prefer_deterministic_simple else ""}><label for='prefer_deterministic_simple'>Prefer deterministic explanation for simple questions</label></div>
<button>Save settings</button> <a class='button secondary' href='/'>Back</a></form>
<h2>Repository Discovery</h2>
<div class='grid'>
<div class='mini'><strong>Scan boundaries</strong><p>Default scans stay inside common project folders. Symlinks, hidden folders, network shares, removable drives, and dependency caches are skipped by default.</p></div>
<div class='mini'><strong>Review first</strong><p>Repositories are shown before analysis, online lookup, or app creation.</p></div>
</div>
<p><a class='button secondary' href='/discovery'>Discovered Repositories</a> <a class='button secondary' href='/sources'>AI and Skills</a> <a class='button secondary' href='/recipes'>Terminal Recipes</a></p>"""
    return page(body, guide_context={"mode": "forge_guide", "projectId": "cli-ui-forge"})


def _settings_from_form(form: dict[str, list[str]]) -> AISettings:
    current = load_ai_settings()
    payload = current.to_dict()
    payload.update(
        {
            "enable_local_ai": form.get("enable_local_ai", [""])[0] == "yes",
            "ollama_base_url": form.get("ollama_base_url", [current.ollama_base_url])[0],
            "allow_external_ollama_url": form.get("allow_external_ollama_url", [""])[0] == "yes",
            "selected_model": form.get("selected_model", [current.selected_model])[0],
            "request_timeout": form.get("request_timeout", [str(current.request_timeout)])[0],
            "max_response_tokens": form.get("max_response_tokens", [str(current.max_response_tokens)])[0],
            "explanation_level": form.get("explanation_level", [current.explanation_level])[0],
            "save_assistant_history": form.get("save_assistant_history", [""])[0] == "yes",
            "include_command_output": form.get("include_command_output", [""])[0] == "yes",
            "include_readme_files": form.get("include_readme_files", ["yes"])[0] == "yes",
            "include_schema_evidence": form.get("include_schema_evidence", ["yes"])[0] == "yes",
            "enable_generated_app_assistant": form.get("enable_generated_app_assistant", ["yes"])[0] == "yes",
            "prefer_deterministic_simple": form.get("prefer_deterministic_simple", ["yes"])[0] == "yes",
        }
    )
    settings = AISettings.from_dict(payload)
    ensure_allowed_base_url(settings.ollama_base_url, allow_external=settings.allow_external_ollama_url)
    return settings


class Handler(BaseHTTPRequestHandler):
    def parse_request(self) -> bool:
        # Refuse any Host that isn't this machine on this port, so a web page
        # can't reach this server through DNS rebinding.
        if not super().parse_request():
            return False
        port = getattr(self.server, "server_port", None)
        host = (self.headers.get("Host") or "").strip().lower()
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}
        if host not in allowed:
            self.send_error(421, "Misdirected Request")
            return False
        return True

    def _form(self) -> dict[str, list[str]]:
        length = int(self.headers.get("Content-Length", "0"))
        if length > 80_000:
            raise ValueError("Request is too large.")
        return urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8"), keep_blank_values=True)

    def _json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length > 80_000:
            raise ValueError("Request is too large.")
        raw = self.rfile.read(length).decode("utf-8") if length else "{}"
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("JSON object expected.")
        return payload

    def _send(self, payload: bytes, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        encoded = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    def _csrf_header_ok(self) -> bool:
        return self.headers.get("X-CSRF-Token") == CSRF

    def do_GET(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        if path == "/":
            self._send(render_home())
            return
        if path == "/settings":
            self._send(render_settings())
            return
        if path == "/import":
            self._send(render_import_app())
            return
        if path == "/discovery":
            params = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query, keep_blank_values=True)
            self._send(render_discovery(view=params.get("view", [""])[0][:80]))
            return
        if path.startswith("/discovery/"):
            repo_id = urllib.parse.unquote(path[len("/discovery/") :])
            if "/" in repo_id or not repo_id:
                self._send(page("<h1>Not found</h1>"), 404)
                return
            self._send(render_repository_detail(repo_id))
            return
        if path == "/sources":
            self._send(render_sources())
            return
        if path.startswith("/sources/"):
            source_id = urllib.parse.unquote(path[len("/sources/") :])
            if "/" in source_id or not source_id:
                self._send(page("<h1>Not found</h1>"), 404)
                return
            self._send(render_source_detail(source_id))
            return
        if path == "/recipes":
            self._send(render_recipes())
            return
        if path.startswith("/recipes/"):
            recipe_id = urllib.parse.unquote(path[len("/recipes/") :])
            if "/" in recipe_id or not recipe_id:
                self._send(page("<h1>Not found</h1>"), 404)
                return
            self._send(render_recipe_detail(recipe_id))
            return
        if path == "/projects":
            self._send(render_projects())
            return
        if path.startswith("/projects/"):
            project_id = urllib.parse.unquote(path[len("/projects/") :])
            if "/" in project_id or not project_id:
                self._send(page("<h1>Not found</h1>"), 404)
                return
            self._send(render_project_detail(project_id))
            return
        if path == "/brain":
            self._send(render_brain_overview())
            return
        if path == "/brain/search":
            self._send(render_brain_search())
            return
        if path == "/brain/timeline":
            self._send(render_brain_timeline())
            return
        if path == "/brain/patterns":
            self._send(render_brain_patterns())
            return
        if path == "/brain/skills":
            self._send(render_brain_skills())
            return
        if path.startswith("/brain/skills/"):
            skill_id = urllib.parse.unquote(path[len("/brain/skills/") :])
            if "/" in skill_id or not skill_id:
                self._send(page("<h1>Not found</h1>"), 404)
                return
            self._send(render_brain_skill_detail(skill_id))
            return
        if path == "/brain/candidates":
            self._send(render_brain_candidates())
            return
        if path == "/brain/feedback":
            self._send(render_brain_feedback())
            return
        if path == "/brain/controls":
            self._send(render_brain_controls())
            return
        if path.startswith("/api/brain/"):
            self._handle_brain_get(path, urllib.parse.urlparse(self.path).query)
            return
        if path == "/api/skills" or path.startswith("/api/skills/"):
            self._handle_skills_get(path)
            return
        if path == "/api/studio/status" or path == "/api/studio/projects" or path.startswith("/api/studio/projects/"):
            self._handle_studio_get(path)
            return
        if path.startswith("/api/discovery/") or path == "/api/settings/scan-roots":
            self._handle_discovery_get(path)
            return
        if path == "/api/skill-sources" or path.startswith("/api/skill-sources/"):
            self._handle_skill_sources_get(path)
            return
        if path == "/api/recipes" or path.startswith("/api/recipes/"):
            self._handle_recipes_get(path)
            return
        if path == "/api/ai/status":
            settings = load_ai_settings()
            self._send_json(
                {
                    "status": ollama_status(settings).to_dict(),
                    "settings": settings.to_dict(),
                    "recommended_models": RECOMMENDED_MODELS,
                }
            )
            return
        if path == "/api/ai/models":
            settings = load_ai_settings()
            status = ollama_status(settings)
            self._send_json({"models": status.installed_models, "recommended_models": RECOMMENDED_MODELS})
            return
        self._send(page("<h1>Not found</h1>"), 404)

    def do_DELETE(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        if not self._csrf_header_ok():
            self._send_json({"error": "Invalid session token"}, 403)
            return
        prefix = "/api/ai/history/"
        if path.startswith(prefix):
            project_id = urllib.parse.unquote(path[len(prefix) :]) or "cli-ui-forge"
            get_storage().clear_history(project_id)
            self._send_json({"ok": True})
            return
        scan_root_prefix = "/api/settings/scan-roots/"
        if path.startswith(scan_root_prefix):
            root = urllib.parse.unquote(path[len(scan_root_prefix) :])
            self._send_json(get_discovery().remove_scan_root(root))
            return
        source_prefix = "/api/skill-sources/"
        if path.startswith(source_prefix):
            source_id = urllib.parse.unquote(path[len(source_prefix) :])
            if "/" in source_id or not source_id:
                self._send_json({"error": "Not found"}, 404)
                return
            self._send_json(get_discovery().delete_skill_source(source_id))
            return
        self._send_json({"error": "Not found"}, 404)

    def do_POST(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        if path.startswith("/api/ai/"):
            self._handle_ai_post(path)
            return
        if path.startswith("/api/studio/"):
            self._handle_studio_post(path)
            return
        if path.startswith("/api/discovery/") or path == "/api/settings/scan-roots":
            self._handle_discovery_post(path)
            return
        if path.startswith("/api/skill-sources"):
            self._handle_skill_sources_post(path)
            return
        if path.startswith("/api/recipes"):
            self._handle_recipes_post(path)
            return
        if path.startswith("/api/brain/") or path.startswith("/api/skills/"):
            self._handle_brain_or_skill_post(path)
            return
        try:
            form = self._form()
        except ValueError as exc:
            self._send(page(f"<h1>{esc(exc)}</h1>"), 400)
            return
        if form.get("csrf", [""])[0] != CSRF:
            self._send(page("<h1>Invalid session token</h1>"), 403)
            return
        if path == "/brain/search":
            self._send(render_brain_search_results(form))
            return
        if path == "/discovery/opt-in":
            choice = form.get("choice", ["not_now"])[0]
            get_storage().save_settings(
                {"prompt_answered": True, "scan_when_started": choice == "defaults", "never_scan": choice == "never"},
                key="repository_discovery",
            )
            if choice == "defaults":
                try:
                    summary = get_discovery().scan(use_defaults=True)
                except ValueError as exc:
                    self._send(render_discovery(str(exc)), 400)
                    return
                self._send(
                    render_discovery(f"Scan completed: {summary['repositories_found']} repository candidate(s).")
                )
                return
            if choice == "choose":
                self._send(render_discovery("Choose one or more folders to scan."))
                return
            self._send(render_home("Repository discovery preference saved."))
            return
        if path == "/discovery/scan":
            roots = [item.strip() for item in form.get("roots", [""])[0].splitlines() if item.strip()]
            use_defaults = form.get("use_defaults", [""])[0] == "yes"
            try:
                summary = get_discovery().scan(roots or None, use_defaults=use_defaults)
            except ValueError as exc:
                self._send(render_discovery(str(exc)), 400)
                return
            self._send(render_discovery(f"Scan completed: {summary['repositories_found']} repository candidate(s)."))
            return
        if path.startswith("/discovery/"):
            self._handle_discovery_form(path)
            return
        if path == "/sources":
            try:
                skill_source = get_discovery().add_skill_source(
                    form.get("locator", [""])[0],
                    source_type=form.get("source_type", [""])[0],
                    name=form.get("name", [""])[0],
                )
            except ValueError as exc:
                self._send(render_sources(str(exc)), 400)
                return
            self._send(render_source_detail(str(skill_source["source_id"]), "Source added."))
            return
        if path.startswith("/sources/"):
            self._handle_source_form(path, form)
            return
        if path == "/recipes":
            try:
                recipe = get_discovery().add_terminal_recipe(form.get("command_text", [""])[0])
            except ValueError as exc:
                self._send(render_recipes(str(exc)), 400)
                return
            self._send(render_recipe_detail(str(recipe["recipe_id"])))
            return
        if path == "/import":
            import_source = form.get("source", [""])[0]
            try:
                project = get_studio().import_source(import_source)
            except ValueError as exc:
                self._send(render_import_app(str(exc), import_source), 400)
                return
            self._send(render_project_detail(str(project["project_id"])))
            return
        if path == "/brain/feedback":
            self._handle_brain_feedback_form(form)
            return
        if path.startswith("/brain/candidates/"):
            self._handle_brain_candidate_form(path)
            return
        if path.startswith("/brain/skills/"):
            self._handle_brain_skill_form(path)
            return
        if path.startswith("/brain/controls/"):
            self._handle_brain_controls_form(path, form)
            return
        if path == "/settings":
            try:
                old = load_ai_settings()
                settings = _settings_from_form(form)
                save_ai_settings(settings)
                storage = get_storage()
                if old.enable_local_ai != settings.enable_local_ai:
                    storage.record_audit({"event": "local_ai_enabled", "enabled": settings.enable_local_ai})
                if old.selected_model != settings.selected_model:
                    storage.record_audit({"event": "model_selected", "model": settings.selected_model})
            except Exception as exc:
                self._send(render_settings(str(exc)), 400)
                return
            self._send(render_settings("Settings saved."))
            return
        if path == "/analyze":
            target = form.get("target", [""])[0]
            settings = load_ai_settings()
            model = form.get("model", [settings.selected_model or DEFAULT_MODEL])[0] or DEFAULT_MODEL
            try:
                item = analyze(target, use_ai=form.get("use_ai", [""])[0] == "yes", model=model)
            except Exception as exc:
                self._send(render_home(str(exc)), 400)
                return
            ANALYSES[item.analysis_id] = item
            storage = get_storage()
            storage.record_analysis(item.to_dict())
            brain = storage.brain()
            episode_id = episode_from_analysis(brain, item)
            brain.append_event(
                "target_analyzed",
                item.to_dict(),
                project_id="cli-ui-forge",
                application_id=item.display_name,
                episode_id=episode_id,
                trust_level="deterministically_observed",
                provenance={"source": "server.analyze"},
            )
            self._send(render_analysis(item))
            return
        if path == "/generate":
            analysis_id = form.get("analysis_id", [""])[0]
            cached = ANALYSES.pop(analysis_id, None)
            if not isinstance(cached, Analysis) or form.get("approve", [""])[0] != "yes":
                self._send(page("<h1>Generation approval is required</h1>"), 400)
                return
            try:
                result = generate_app(cached, guide_enabled=form.get("guide_enabled", [""])[0] == "yes")
            except Exception as exc:
                self._send(page(f"<h1>Generation failed</h1><pre>{esc(exc)}</pre>"), 500)
                return
            storage = get_storage()
            storage.record_generation(
                {"analysis_id": cached.analysis_id, "app_id": Path(result["app_dir"]).name, **result}
            )
            brain = storage.brain()
            episode_id = episode_from_analysis(
                brain,
                cached,
                outcome="success",
                confirmation_status="generated",
                generator_config={"guide_enabled": form.get("guide_enabled", [""])[0] == "yes", **result},
            )
            brain.append_event(
                "wrapper_generated",
                {"analysis_id": cached.analysis_id, **result},
                project_id="cli-ui-forge",
                application_id=cached.display_name,
                episode_id=episode_id,
                trust_level="deterministically_observed",
                provenance={"source": "server.generate"},
            )
            locations = "".join(
                f"<li><strong>{esc(key)}:</strong> <code>{esc(value or 'not created')}</code></li>"
                for key, value in result.items()
            )
            self._send(
                page(
                    f"<h1>Desktop app created</h1><p>The wrapper is ready.</p><ul>{locations}</ul>"
                    f"<p>Open the desktop icon or run <code>{esc(result['launcher'])}</code>.</p>"
                    "<p><a href='/'>Generate another</a></p>"
                )
            )
            return
        self._send(page("<h1>Not found</h1>"), 404)

    def _handle_discovery_get(self, path: str) -> None:
        discovery = get_discovery()
        try:
            if path == "/api/discovery/status":
                self._send_json(discovery.status())
                return
            if path == "/api/discovery/repositories":
                params = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query, keep_blank_values=True)
                self._send_json(
                    {
                        "repositories": discovery.list_repositories(
                            include_ignored=params.get("include_ignored", [""])[0].lower() in {"1", "true", "yes"},
                            view=params.get("view", [""])[0][:80],
                        )
                    }
                )
                return
            prefix = "/api/discovery/repositories/"
            if path.startswith(prefix):
                repo_id = urllib.parse.unquote(path[len(prefix) :])
                if "/" in repo_id or not repo_id:
                    self._send_json({"error": "Not found"}, 404)
                    return
                self._send_json({"repository": discovery.get_repository(repo_id)})
                return
            if path == "/api/settings/scan-roots":
                self._send_json({"roots": discovery.list_scan_roots(include_disabled=True)})
                return
            self._send_json({"error": "Not found"}, 404)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, 400)

    def _handle_skill_sources_get(self, path: str) -> None:
        discovery = get_discovery()
        try:
            if path == "/api/skill-sources":
                self._send_json({"sources": discovery.list_skill_sources()})
                return
            prefix = "/api/skill-sources/"
            source_id = urllib.parse.unquote(path[len(prefix) :])
            if "/" in source_id or not source_id:
                self._send_json({"error": "Not found"}, 404)
                return
            self._send_json({"source": discovery.get_skill_source(source_id)})
        except ValueError as exc:
            self._send_json({"error": str(exc)}, 400)

    def _handle_recipes_get(self, path: str) -> None:
        discovery = get_discovery()
        try:
            if path == "/api/recipes":
                self._send_json({"recipes": discovery.list_terminal_recipes()})
                return
            prefix = "/api/recipes/"
            recipe_id = urllib.parse.unquote(path[len(prefix) :])
            if "/" in recipe_id or not recipe_id:
                self._send_json({"error": "Not found"}, 404)
                return
            self._send_json({"recipe": discovery.get_terminal_recipe(recipe_id)})
        except ValueError as exc:
            self._send_json({"error": str(exc)}, 400)

    def _handle_discovery_post(self, path: str) -> None:
        if not self._csrf_header_ok():
            self._send_json({"error": "Invalid session token"}, 403)
            return
        try:
            payload = self._json()
            discovery = get_discovery()
            if path == "/api/discovery/scan":
                roots = payload.get("roots") if isinstance(payload.get("roots"), list) else None
                root_values = [str(item) for item in roots] if roots is not None else None
                self._send_json(
                    {
                        "scan": discovery.scan(
                            root_values,
                            use_defaults=bool(payload.get("use_defaults", False)),
                            max_depth=int(payload.get("max_depth", 4)),
                            max_repositories=int(payload.get("max_repositories", 200)),
                        )
                    }
                )
                return
            if path == "/api/discovery/cancel":
                self._send_json(discovery.cancel_scan())
                return
            if path == "/api/discovery/analyze":
                self._send_json(
                    {
                        "intelligence": discovery.analyze_repository(
                            str(payload.get("repo_id") or ""),
                            worktree_id=str(payload.get("worktree_id") or ""),
                        )
                    }
                )
                return
            if path == "/api/discovery/research":
                self._send_json(
                    {
                        "intelligence": discovery.research_repository(
                            str(payload.get("repo_id") or ""),
                            approved_online=bool(payload.get("approved_online", False)),
                        )
                    }
                )
                return
            if path == "/api/discovery/ignore":
                self._send_json(
                    discovery.ignore_repository(
                        str(payload.get("repo_id") or ""),
                        reason=str(payload.get("reason") or "user"),
                    )
                )
                return
            if path == "/api/discovery/unignore":
                self._send_json(discovery.unignore_repository(str(payload.get("repo_id") or "")))
                return
            if path == "/api/settings/scan-roots":
                self._send_json({"root": discovery.add_scan_root(str(payload.get("path") or ""))})
                return
            self._send_json({"error": "Not found"}, 404)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)

    def _handle_skill_sources_post(self, path: str) -> None:
        if not self._csrf_header_ok():
            self._send_json({"error": "Invalid session token"}, 403)
            return
        try:
            payload = self._json()
            discovery = get_discovery()
            if path == "/api/skill-sources":
                self._send_json(
                    {
                        "source": discovery.add_skill_source(
                            str(payload.get("locator") or ""),
                            source_type=str(payload.get("source_type") or ""),
                            name=str(payload.get("name") or ""),
                            description=str(payload.get("description") or ""),
                            purpose=str(payload.get("purpose") or ""),
                            tags=payload.get("tags") if isinstance(payload.get("tags"), list) else [],
                        )
                    }
                )
                return
            prefix = "/api/skill-sources/"
            if not path.startswith(prefix):
                self._send_json({"error": "Not found"}, 404)
                return
            suffix = path[len(prefix) :]
            source_id, _, action = suffix.partition("/")
            source_id = urllib.parse.unquote(source_id)
            if not source_id or not action:
                self._send_json({"error": "Not found"}, 404)
                return
            if action == "inspect":
                self._send_json(
                    {
                        "source": discovery.inspect_skill_source(
                            source_id, approved_network=bool(payload.get("approved_online", False))
                        )
                    }
                )
                return
            if action == "quarantine":
                self._send_json(
                    {
                        "source": discovery.quarantine_skill_source(
                            source_id,
                            approved_download=bool(payload.get("approved_download", False)),
                        )
                    }
                )
                return
            if action == "approve":
                self._send_json({"source": discovery.approve_skill_source(source_id)})
                return
            if action == "enable":
                self._send_json({"source": discovery.enable_skill_source(source_id)})
                return
            if action == "disable":
                self._send_json({"source": discovery.disable_skill_source(source_id)})
                return
            if action == "update-check":
                self._send_json(
                    {
                        "update": discovery.update_check_skill_source(
                            source_id,
                            approved_network=bool(payload.get("approved_online", False)),
                        )
                    }
                )
                return
            if action == "rollback":
                self._send_json({"rollback": discovery.rollback_skill_source(source_id)})
                return
            self._send_json({"error": "Not found"}, 404)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)

    def _handle_recipes_post(self, path: str) -> None:
        if not self._csrf_header_ok():
            self._send_json({"error": "Invalid session token"}, 403)
            return
        try:
            payload = self._json()
            discovery = get_discovery()
            if path == "/api/recipes":
                self._send_json({"recipe": discovery.add_terminal_recipe(str(payload.get("command") or ""))})
                return
            self._send_json({"error": "Not found"}, 404)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)

    def _handle_discovery_form(self, path: str) -> None:
        suffix = path[len("/discovery/") :]
        repo_id, _, action = suffix.partition("/")
        repo_id = urllib.parse.unquote(repo_id)
        discovery = get_discovery()
        try:
            if action == "analyze":
                discovery.analyze_repository(repo_id)
                self._send(render_repository_detail(repo_id, "Local analysis completed."))
                return
            if action == "research":
                discovery.research_repository(repo_id, approved_online=True)
                self._send(render_repository_detail(repo_id, "Online research completed."))
                return
            if action == "ignore":
                discovery.ignore_repository(repo_id)
                self._send(render_discovery("Repository ignored."))
                return
            self._send(page("<h1>Not found</h1>"), 404)
        except ValueError as exc:
            self._send(render_repository_detail(repo_id, str(exc)), 400)

    def _handle_source_form(self, path: str, form: dict[str, list[str]]) -> None:
        suffix = path[len("/sources/") :]
        source_id, _, action = suffix.partition("/")
        source_id = urllib.parse.unquote(source_id)
        discovery = get_discovery()
        try:
            if action == "inspect":
                discovery.inspect_skill_source(
                    source_id,
                    approved_network=form.get("approve_online", [""])[0] == "yes",
                )
                self._send(render_source_detail(source_id, "Source inspected."))
                return
            if action == "quarantine":
                discovery.quarantine_skill_source(
                    source_id,
                    approved_download=form.get("approve_download", [""])[0] == "yes",
                )
                self._send(render_source_detail(source_id, "Source quarantined."))
                return
            if action == "approve":
                discovery.approve_skill_source(source_id)
                self._send(render_source_detail(source_id, "Source approved for retrieval only."))
                return
            if action == "enable":
                discovery.enable_skill_source(source_id)
                self._send(render_source_detail(source_id, "Source enabled for retrieval only."))
                return
            if action == "disable":
                discovery.disable_skill_source(source_id)
                self._send(render_source_detail(source_id, "Source disabled."))
                return
            if action == "update-check":
                discovery.update_check_skill_source(
                    source_id,
                    approved_network=form.get("approve_online", [""])[0] == "yes",
                )
                self._send(render_source_detail(source_id, "Update check recorded."))
                return
            if action == "rollback":
                discovery.rollback_skill_source(source_id)
                self._send(render_source_detail(source_id, "Rollback remains available."))
                return
            self._send(page("<h1>Not found</h1>"), 404)
        except ValueError as exc:
            self._send(render_source_detail(source_id, str(exc)), 400)

    def _handle_ai_post(self, path: str) -> None:
        if not self._csrf_header_ok():
            self._send_json({"error": "Invalid session token"}, 403)
            return
        try:
            payload = self._json()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        if path == "/api/ai/stop":
            request_id = str(payload.get("request_id", ""))
            stopped = _CANCELLATION.stop(request_id)
            self._send_json({"ok": True, "stopped": stopped})
            return
        if path not in {"/api/ai/explain", "/api/ai/chat"}:
            self._send_json({"error": "Not found"}, 404)
            return
        try:
            settings = load_ai_settings()
            request = GuideRequest.from_payload(payload, settings)
            if request.model and request.model != settings.selected_model:
                settings.selected_model = request.model
                get_storage().record_audit({"event": "model_selected", "model": request.model})
            settings.explanation_level = request.explanation_level
            save_ai_settings(settings)
            analysis = ANALYSES.get(request.analysis_id or "")
            service = LocalGuideService(REPO_ROOT, get_storage(), _CANCELLATION)
            response = service.explain(request, settings, analysis)
        except Exception as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        self._send_json(response.to_dict())

    def _handle_studio_get(self, path: str) -> None:
        try:
            studio = get_studio()
            if path == "/api/studio/status":
                self._send_json(studio.status())
                return
            if path == "/api/studio/projects":
                self._send_json({"projects": studio.list_projects()})
                return
            prefix = "/api/studio/projects/"
            if path.startswith(prefix):
                project_id = urllib.parse.unquote(path[len(prefix) :])
                if "/" in project_id or not project_id:
                    self._send_json({"error": "Not found"}, 404)
                    return
                self._send_json({"project": studio.get_project(project_id)})
                return
            self._send_json({"error": "Not found"}, 404)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, 400)

    def _handle_studio_post(self, path: str) -> None:
        if not self._csrf_header_ok():
            self._send_json({"error": "Invalid session token"}, 403)
            return
        try:
            payload = self._json()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        try:
            if path == "/api/studio/import":
                source = str(payload.get("source", ""))[:4000]
                self._send_json({"project": get_studio().import_source(source)})
                return
            self._send_json({"error": "Not found"}, 404)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, 400)

    def _handle_brain_get(self, path: str, query: str = "") -> None:
        brain = get_brain()
        params = urllib.parse.parse_qs(query, keep_blank_values=True)
        project_id = params.get("project_id", [""])[0][:160] or None
        if path == "/api/brain/status":
            self._send_json(brain.status().to_dict())
            return
        if path == "/api/brain/events":
            self._send_json({"events": brain.list_events(project_id=project_id, limit=100)})
            return
        if path == "/api/brain/episodes":
            self._send_json({"episodes": brain.list_episodes(project_id=project_id, limit=100)})
            return
        if path == "/api/brain/memories":
            results = [
                item.to_dict() for item in brain.search("", {"project_id": project_id} if project_id else {}, limit=50)
            ]
            self._send_json({"memories": results})
            return
        if path == "/api/brain/feedback":
            self._send_json({"feedback": brain.list_feedback(project_id=project_id, limit=100)})
            return
        if path == "/api/brain/snapshots":
            self._send_json({"snapshots": brain.list_snapshots(project_id=project_id, limit=100)})
            return
        if path == "/api/brain/candidates":
            self._send_json({"candidates": brain.list_candidates(project_id=project_id)})
            return
        self._send_json({"error": "Not found"}, 404)

    def _handle_skills_get(self, path: str) -> None:
        registry = get_skill_registry()
        try:
            registry.register_builtins()
            if path == "/api/skills":
                self._send_json({"skills": [skill.to_dict() for skill in registry.list_skills()]})
                return
            if path == "/api/skills/recommendations":
                params = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query, keep_blank_values=True)
                context = {
                    "framework": params.get("framework", [""])[0][:80],
                    "language": params.get("language", [""])[0][:80],
                    "packaging_target": params.get("packaging_target", [""])[0][:120],
                    "interactive": params.get("interactive", [""])[0].lower() in {"1", "true", "yes"},
                    "previous_failure": params.get("previous_failure", [""])[0].lower() in {"1", "true", "yes"},
                }
                self._send_json({"recommendations": registry.recommend(context)})
                return
            prefix = "/api/skills/"
            skill_id = urllib.parse.unquote(path[len(prefix) :])
            if "/" in skill_id or not skill_id:
                self._send_json({"error": "Not found"}, 404)
                return
            self._send_json({"skill": registry.load_skill(skill_id).to_dict()})
        except ValueError as exc:
            self._send_json({"error": str(exc)}, 400)

    def _handle_brain_or_skill_post(self, path: str) -> None:
        if not self._csrf_header_ok():
            self._send_json({"error": "Invalid session token"}, 403)
            return
        try:
            payload = self._json()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        try:
            if path == "/api/brain/search":
                query = str(payload.get("query", ""))[:1000]
                filters = payload.get("filters", {}) if isinstance(payload.get("filters"), dict) else {}
                results = [item.to_dict() for item in get_brain().search(query, filters, limit=25)]
                self._send_json({"results": results})
                return
            if path == "/api/brain/feedback":
                feedback = record_feedback(
                    get_brain(),
                    str(payload.get("feedback_type", ""))[:120],
                    str(payload.get("target_type", ""))[:80],
                    str(payload.get("target_id", ""))[:160],
                    str(payload.get("rating", ""))[:80],
                    payload.get("payload") if isinstance(payload.get("payload"), dict) else {},
                    project_id=str(payload.get("project_id") or "cli-ui-forge")[:160],
                )
                get_storage().record_audit({"event": "brain_feedback_recorded", "feedback_id": feedback.feedback_id})
                self._send_json({"feedback": feedback.to_dict()})
                return
            if path == "/api/brain/rebuild-fts":
                project_id = str(payload.get("project_id") or "")[:160] or None
                indexed = get_brain().rebuild_fts(project_id)
                get_storage().record_audit({"event": "brain_fts_rebuilt", "indexed_items": indexed})
                self._send_json({"indexed_items": indexed})
                return
            if path == "/api/brain/snapshot":
                snapshot_id = get_brain().create_snapshot(str(payload.get("reason") or "manual")[:120])
                get_storage().record_audit({"event": "brain_snapshot_created", "snapshot_id": snapshot_id})
                self._send_json({"snapshot_id": snapshot_id})
                return
            if path == "/api/brain/export":
                project_id = str(payload.get("project_id") or "")[:160] or None
                self._send_json({"export": get_brain().export_project(project_id)})
                return
            if path == "/api/brain/import":
                import_payload = payload.get("export")
                if not isinstance(import_payload, dict):
                    self._send_json({"error": "Import payload must be an export object."}, 400)
                    return
                get_brain().import_payload(import_payload)
                get_storage().record_audit({"event": "brain_import_completed"})
                self._send_json({"ok": True})
                return
            prefix = "/api/brain/candidates/"
            if path.startswith(prefix):
                suffix = path[len(prefix) :]
                candidate_id, _, action = suffix.partition("/")
                candidate_id = urllib.parse.unquote(candidate_id)[:160]
                brain = get_brain()
                if action == "evaluate":
                    evaluation = EvaluationService(brain).evaluate(candidate_id)
                    get_storage().record_audit({"event": "brain_candidate_evaluated", "candidate_id": candidate_id})
                    self._send_json({"evaluation": evaluation.to_dict()})
                    return
                if action == "approve":
                    fact_id = PromotionService(brain).approve(candidate_id)
                    get_storage().record_audit(
                        {"event": "brain_candidate_approved", "candidate_id": candidate_id, "fact_id": fact_id}
                    )
                    self._send_json({"fact_id": fact_id})
                    return
                if action == "reject":
                    PromotionService(brain).reject(candidate_id)
                    get_storage().record_audit({"event": "brain_candidate_rejected", "candidate_id": candidate_id})
                    self._send_json({"ok": True})
                    return
                if action == "quarantine":
                    PromotionService(brain).quarantine(candidate_id)
                    get_storage().record_audit({"event": "brain_candidate_quarantined", "candidate_id": candidate_id})
                    self._send_json({"ok": True})
                    return
                if action == "request-more-evidence":
                    PromotionService(brain).request_more_evidence(candidate_id)
                    get_storage().record_audit(
                        {"event": "brain_candidate_more_evidence_requested", "candidate_id": candidate_id}
                    )
                    self._send_json({"ok": True})
                    return
            if path.startswith("/api/skills/"):
                suffix = path[len("/api/skills/") :]
                if suffix == "install-candidate":
                    self._send_json(
                        {"error": "Candidate skill installation requires a reviewed local skill path."}, 400
                    )
                    return
                skill_id, _, action = suffix.partition("/")
                registry = get_skill_registry()
                registry.register_builtins()
                if action == "enable":
                    registry.enable(urllib.parse.unquote(skill_id))
                    get_storage().record_audit({"event": "brain_skill_enabled", "skill_id": skill_id})
                    self._send_json({"ok": True})
                    return
                if action == "disable":
                    registry.disable(urllib.parse.unquote(skill_id))
                    get_storage().record_audit({"event": "brain_skill_disabled", "skill_id": skill_id})
                    self._send_json({"ok": True})
                    return
            self._send_json({"error": "Not found"}, 404)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, 400)

    def _handle_brain_feedback_form(self, form: dict[str, list[str]]) -> None:
        try:
            feedback = record_feedback(
                get_brain(),
                form.get("feedback_type", [""])[0][:120],
                form.get("target_type", [""])[0][:80],
                form.get("target_id", [""])[0][:160],
                form.get("rating", [""])[0][:80],
                {},
                project_id=form.get("project_id", ["cli-ui-forge"])[0][:160] or "cli-ui-forge",
            )
            get_storage().record_audit({"event": "brain_feedback_recorded", "feedback_id": feedback.feedback_id})
            self._send(render_brain_feedback("Feedback recorded."))
        except ValueError as exc:
            self._send(render_brain_feedback(str(exc)), 400)

    def _handle_brain_candidate_form(self, path: str) -> None:
        suffix = path[len("/brain/candidates/") :]
        candidate_id, _, action = suffix.partition("/")
        candidate_id = urllib.parse.unquote(candidate_id)[:160]
        brain = get_brain()
        try:
            if action == "evaluate":
                evaluation = EvaluationService(brain).evaluate(candidate_id)
                get_storage().record_audit({"event": "brain_candidate_evaluated", "candidate_id": candidate_id})
                self._send(render_brain_candidates(f"Evaluation passed: {evaluation.passed}"))
                return
            if action == "approve":
                fact_id = PromotionService(brain).approve(candidate_id)
                get_storage().record_audit(
                    {"event": "brain_candidate_approved", "candidate_id": candidate_id, "fact_id": fact_id}
                )
                self._send(render_brain_candidates(f"Promoted as {fact_id}."))
                return
            if action == "reject":
                PromotionService(brain).reject(candidate_id)
                get_storage().record_audit({"event": "brain_candidate_rejected", "candidate_id": candidate_id})
                self._send(render_brain_candidates("Candidate rejected."))
                return
            if action == "quarantine":
                PromotionService(brain).quarantine(candidate_id)
                get_storage().record_audit({"event": "brain_candidate_quarantined", "candidate_id": candidate_id})
                self._send(render_brain_candidates("Candidate quarantined."))
                return
            self._send(page("<h1>Not found</h1>"), 404)
        except ValueError as exc:
            self._send(render_brain_candidates(str(exc)), 400)

    def _handle_brain_skill_form(self, path: str) -> None:
        suffix = path[len("/brain/skills/") :]
        skill_id, _, action = suffix.partition("/")
        skill_id = urllib.parse.unquote(skill_id)
        registry = get_skill_registry()
        registry.register_builtins()
        try:
            if action == "enable":
                registry.enable(skill_id)
                get_storage().record_audit({"event": "brain_skill_enabled", "skill_id": skill_id})
                self._send(render_brain_skill_detail(skill_id, "Skill enabled."))
                return
            if action == "disable":
                registry.disable(skill_id)
                get_storage().record_audit({"event": "brain_skill_disabled", "skill_id": skill_id})
                self._send(render_brain_skill_detail(skill_id, "Skill disabled."))
                return
            self._send(page("<h1>Not found</h1>"), 404)
        except ValueError as exc:
            self._send(render_brain_skill_detail(skill_id, str(exc)), 400)

    def _handle_brain_controls_form(self, path: str, form: dict[str, list[str]]) -> None:
        brain = get_brain()
        action = path[len("/brain/controls/") :]
        try:
            if action == "snapshot":
                snapshot_id = brain.create_snapshot(form.get("reason", ["manual"])[0][:120] or "manual")
                get_storage().record_audit({"event": "brain_snapshot_created", "snapshot_id": snapshot_id})
                self._send(render_brain_controls(f"Snapshot created: {snapshot_id}"))
                return
            if action == "restore":
                snapshot_id = form.get("snapshot_id", [""])[0][:160]
                brain.create_snapshot("before_restore")
                brain.restore_snapshot(snapshot_id)
                get_storage().record_audit({"event": "brain_snapshot_restored", "snapshot_id": snapshot_id})
                self._send(render_brain_controls(f"Snapshot restored: {snapshot_id}"))
                return
            if action == "export":
                project_id = form.get("project_id", [""])[0][:160] or None
                exported = json.dumps(brain.export_project(project_id), indent=2, sort_keys=True)
                self._send(
                    page(
                        f"<h1>Memory export</h1><p><a class='button secondary' href='/brain/controls'>Controls</a></p><pre>{esc(exported)}</pre>",
                        title="Memory export",
                    )
                )
                return
            if action == "import":
                raw = form.get("payload", [""])[0]
                payload = json.loads(raw)
                if not isinstance(payload, dict):
                    raise ValueError("Import payload must be a JSON object.")
                brain.import_payload(payload)
                get_storage().record_audit({"event": "brain_import_completed"})
                self._send(render_brain_controls("Memory import completed."))
                return
            if action == "rebuild-fts":
                project_id = form.get("project_id", [""])[0][:160] or None
                indexed = brain.rebuild_fts(project_id)
                get_storage().record_audit({"event": "brain_fts_rebuilt", "indexed_items": indexed})
                self._send(render_brain_controls(f"FTS index rebuilt for {indexed} item(s)."))
                return
            if action == "rebuild-embeddings":
                get_storage().record_audit({"event": "brain_embeddings_rebuild_skipped", "reason": "disabled"})
                self._send(
                    render_brain_controls("Semantic embeddings are disabled until explicit local model approval.")
                )
                return
            if action == "disable-semantic":
                get_storage().record_audit({"event": "brain_semantic_retrieval_disabled"})
                self._send(
                    render_brain_controls("Semantic retrieval disabled; keyword and metadata retrieval remain active.")
                )
                return
            if action == "delete-project":
                project_id = form.get("project_id", [""])[0][:160]
                if not project_id or form.get("confirm", [""])[0] != "DELETE":
                    raise ValueError("Project deletion requires a project id and DELETE confirmation.")
                brain.delete_project_memory(project_id)
                get_storage().record_audit({"event": "brain_project_memory_deleted", "project_id": project_id})
                self._send(render_brain_controls(f"Deleted project memory for {project_id}."))
                return
            if action == "tombstone":
                tombstone_id = brain.tombstone(
                    form.get("target_type", [""])[0][:80],
                    form.get("target_id", [""])[0][:160],
                    form.get("reason", [""])[0][:500] or "manual tombstone",
                )
                get_storage().record_audit({"event": "brain_memory_tombstoned", "tombstone_id": tombstone_id})
                self._send(render_brain_controls(f"Tombstone recorded: {tombstone_id}"))
                return
            self._send(page("<h1>Not found</h1>"), 404)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send(render_brain_controls(str(exc)), 400)

    def log_message(self, fmt: str, *args: object) -> None:
        print(f"[forge] {fmt % args}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Turn a local CLI into a reviewable desktop app")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=0, type=int)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    if args.host not in {"127.0.0.1", "localhost"}:
        raise SystemExit("Remote binding is intentionally disabled in this release.")
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"CLI UI Forge: {url}", flush=True)
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
