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
from typing import Any

from .ai import DEFAULT_MODEL
from .ai.models import AISettings, GuideRequest
from .ai.ollama_client import RECOMMENDED_MODELS, ensure_allowed_base_url, is_loopback_url, ollama_status
from .ai.provider import CancellationRegistry, LocalGuideService
from .analyzer import analyze
from .generator import generate_app
from .models import Analysis
from .storage import Storage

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
*{{box-sizing:border-box}}body{{margin:0;background:linear-gradient(135deg,#090b0f,#141820 58%,#101818);color:var(--text);font:16px system-ui,sans-serif}}main{{max-width:1100px;margin:34px auto;padding:18px}}.card{{background:rgba(17,21,29,.95);border:1px solid var(--line);border-radius:8px;padding:25px;box-shadow:0 24px 90px #0009}}h1{{font-size:2rem;margin-top:0}}h2{{margin-top:28px}}input[type=text],input[type=number],select{{width:100%;padding:13px;border:1px solid #40516d;border-radius:8px;background:#090d14;color:var(--text);font-size:1rem}}button,.button{{display:inline-block;padding:12px 18px;border:0;border-radius:8px;background:linear-gradient(90deg,var(--accent),var(--accent2));font-weight:800;color:#06101a;cursor:pointer;margin-top:16px;text-decoration:none}}button.secondary,.button.secondary{{background:#242d39;color:var(--text);border:1px solid var(--line)}}code,pre{{background:#06080d;border:1px solid #253040;border-radius:8px}}code{{padding:2px 6px}}pre{{padding:14px;white-space:pre-wrap;overflow:auto;max-height:360px}}.muted{{color:var(--muted)}}.warn{{color:var(--warn)}}.bad{{color:var(--bad)}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px}}.mini{{padding:14px;background:var(--card2);border:1px solid var(--line);border-radius:8px}}.row{{display:flex;align-items:center;gap:10px;margin-top:13px;flex-wrap:wrap}}.row input{{width:auto}}table{{border-collapse:collapse;width:100%}}th,td{{padding:9px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}}a{{color:#9dc0ff}}</style></head><body><main><div class='card'>{body}</div></main>{assistant_markup(context)}</body></html>""".encode(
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
<p><a class='button secondary' href='/settings'>Local AI settings</a></p>
<form method='post' action='/analyze'><input type='hidden' name='csrf' value='{esc(CSRF)}'>
<label for='target'><h2>What app needs a UI?</h2></label><input autofocus id='target' name='target' type='text' placeholder='Examples: nmap, ~/my-tool/cli.py, ~/Projects/my-cli' required>
<div class='row'><input id='ai' type='checkbox' name='use_ai' value='yes'{" checked" if settings.enable_local_ai and status.service_reachable else ""}><label for='ai'>Use local Ollama to improve detected fields</label></div>
<label for='model'>Ollama model</label><input id='model' name='model' type='text' value='{esc(settings.selected_model or DEFAULT_MODEL)}'>
<button>Analyze app</button></form>"""
    return page(body, guide_context={"mode": "forge_guide", "projectId": "cli-ui-forge"})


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
<button>Save settings</button> <a class='button secondary' href='/'>Back</a></form>"""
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
    def _form(self) -> dict[str, list[str]]:
        length = int(self.headers.get("Content-Length", "0"))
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
        self._send_json({"error": "Not found"}, 404)

    def do_POST(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        if path.startswith("/api/ai/"):
            self._handle_ai_post(path)
            return
        form = self._form()
        if form.get("csrf", [""])[0] != CSRF:
            self._send(page("<h1>Invalid session token</h1>"), 403)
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
            get_storage().record_analysis(item.to_dict())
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
            get_storage().record_generation(
                {"analysis_id": cached.analysis_id, "app_id": Path(result["app_dir"]).name, **result}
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
