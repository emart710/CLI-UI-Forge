from __future__ import annotations

import threading
from pathlib import Path

from cli_ui_forge.models import Analysis
from cli_ui_forge.storage import Storage

from .context_builder import build_context
from .fallback_guide import build_fallback_response, is_simple_question
from .models import AISettings, ContextSection, EvidenceReference, GuideRequest, GuideResponse
from .ollama_client import OllamaClient, OllamaError, ollama_status
from .prompts import build_prompt
from .response_validator import ResponseValidationError, validate_guide_response


class CancellationRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: dict[str, threading.Event] = {}

    def start(self, request_id: str) -> threading.Event:
        with self._lock:
            event = threading.Event()
            if request_id:
                self._events[request_id] = event
            return event

    def stop(self, request_id: str) -> bool:
        with self._lock:
            event = self._events.get(request_id)
            if not event:
                return False
            event.set()
            return True

    def finish(self, request_id: str) -> None:
        with self._lock:
            self._events.pop(request_id, None)


class LocalGuideService:
    def __init__(
        self,
        repo_root: Path | None = None,
        storage: Storage | None = None,
        cancellation: CancellationRegistry | None = None,
    ) -> None:
        self.repo_root = repo_root or Path.cwd()
        self.storage = storage
        self.cancellation = cancellation or CancellationRegistry()

    def explain(
        self,
        request: GuideRequest,
        settings: AISettings,
        analysis: Analysis | None = None,
    ) -> GuideResponse:
        request_id = request.request_id
        event = self.cancellation.start(request_id)
        try:
            context = build_context(request, settings, analysis, self.repo_root)
            self._add_memory_context(context, request)
            if event.is_set():
                return build_fallback_response(request, context, analysis, "The local AI request was cancelled.")
            if settings.prefer_deterministic_simple and is_simple_question(request.question):
                response = build_fallback_response(request, context, analysis)
                self._record(request, response, settings)
                return response
            status = ollama_status(settings)
            if not settings.enable_local_ai:
                response = build_fallback_response(request, context, analysis, "Local AI is disabled in settings.")
                self._record(request, response, settings)
                return response
            if not status.endpoint_allowed:
                response = build_fallback_response(request, context, analysis, status.error)
                self._record(request, response, settings)
                return response
            if not status.service_reachable:
                response = build_fallback_response(
                    request, context, analysis, "Ollama is not reachable on the configured local endpoint."
                )
                self._record(request, response, settings)
                return response
            model = request.model or settings.selected_model
            if model not in status.installed_models:
                response = build_fallback_response(
                    request,
                    context,
                    analysis,
                    f"Configured model `{model}` is not installed locally.",
                )
                self._record(request, response, settings)
                return response
            try:
                raw = OllamaClient(
                    settings.ollama_base_url,
                    allow_external=settings.allow_external_ollama_url,
                ).generate_raw(
                    prompt=build_prompt(context),
                    model=model,
                    timeout=settings.request_timeout,
                    max_tokens=settings.max_response_tokens,
                    format_json=True,
                )
                if event.is_set():
                    response = build_fallback_response(
                        request, context, analysis, "The local AI request was cancelled."
                    )
                else:
                    response = validate_guide_response(
                        raw,
                        known_evidence=context.evidence,
                        allowed_flags=context.allowed_flags,
                        max_chars=settings.max_response_chars,
                    )
            except (OllamaError, ResponseValidationError) as exc:
                response = build_fallback_response(request, context, analysis, str(exc))
            self._record(request, response, settings)
            return response
        finally:
            self.cancellation.finish(request_id)

    def _record(self, request: GuideRequest, response: GuideResponse, settings: AISettings) -> None:
        if not self.storage:
            return
        self.storage.record_audit(
            {
                "event": "assistant_request_made",
                "project_id": request.project_id,
                "mode": request.mode,
                "response_source": response.response_source,
            }
        )
        if response.response_source == "deterministic_fallback":
            self.storage.record_audit({"event": "fallback_used", "project_id": request.project_id})
        if response.warnings:
            self.storage.record_audit(
                {"event": "assistant_error", "project_id": request.project_id, "warning": response.warnings[0]}
            )
        if settings.save_assistant_history:
            self.storage.append_history(
                request.project_id,
                {
                    "mode": request.mode,
                    "question": request.question,
                    "answer": response.answer,
                    "response_source": response.response_source,
                    "confidence": response.confidence,
                },
            )

    def _add_memory_context(self, context, request: GuideRequest) -> None:
        if not self.storage:
            return
        try:
            results = self.storage.brain().search(
                request.question,
                {"project_id": request.project_id},
                limit=5,
            )
        except Exception:
            return
        if not results:
            return
        lines = []
        for result in results:
            lines.append(
                f"- {result.item_type} {result.item_id}: {result.title}; trust={result.trust_level}; excerpt={result.snippet[:240]}"
            )
        context.add_section(
            ContextSection(
                title="Second Brain memory retrieval",
                source_type="second_brain_memory",
                content="\n".join(lines),
                evidence=EvidenceReference(
                    source_type="second_brain_memory",
                    label="Retrieved previous CLI UI Forge experience",
                    detail="Prior project memory retrieved by keyword/metadata search; provenance remains separate from current app evidence.",
                ),
                untrusted=False,
            )
        )
