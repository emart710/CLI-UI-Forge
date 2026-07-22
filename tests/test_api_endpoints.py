from __future__ import annotations

import io
import json
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from cli_ui_forge import server
from cli_ui_forge.ai.models import AISettings
from cli_ui_forge.ai.ollama_client import OllamaEndpointRejected
from cli_ui_forge.models import Analysis, CliField
from cli_ui_forge.storage import Storage


class HeaderMap(dict[str, str]):
    def get(self, key: str, default: str | None = None) -> str | None:
        return super().get(key, default)


def make_analysis() -> Analysis:
    return Analysis(
        analysis_id="api-analysis",
        requested_target="demo",
        display_name="API Demo",
        base_command=["demo"],
        working_directory=None,
        framework="argparse",
        help_text="usage: demo --name NAME",
        fields=[CliField(name="name", flags=["--name"], required=True, description="Name")],
    )


class CapturedHandler(server.Handler):
    def __init__(self, payload: dict[str, Any] | bytes = b"", csrf: bool = True, path: str = "/api/ai/chat") -> None:
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        self.headers = HeaderMap(
            {
                "Content-Length": str(len(body)),
                "X-CSRF-Token": server.CSRF if csrf else "wrong",
            }
        )
        self.rfile = io.BytesIO(body)
        self.path = path
        self.sent_status = 0
        self.sent_payload: dict[str, Any] = {}

    def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        self.sent_status = status
        self.sent_payload = payload


class ApiEndpointTests(unittest.TestCase):
    def test_render_pages_and_settings_validation(self) -> None:
        analysis = make_analysis()
        status_payload = {
            "service_reachable": False,
            "configured_model": "qwen2.5-coder:1.5b",
            "configured_model_available": False,
            "installed_models": [],
        }
        with (
            patch("cli_ui_forge.server.load_ai_settings", return_value=AISettings(enable_local_ai=False)),
            patch("cli_ui_forge.server.ollama_status") as status,
        ):
            status.return_value.to_dict.return_value = status_payload
            status.return_value.service_reachable = False
            status.return_value.configured_model_available = False
            status.return_value.installed_models = []
            home = server.render_home()
            settings = server.render_settings()
            analysis_page = server.render_analysis(analysis)
        self.assertIn(b"Ask Local Guide", home)
        self.assertIn(b"Local AI settings", settings)
        self.assertIn(b"Review analysis", analysis_page)

        form = {
            "enable_local_ai": ["yes"],
            "ollama_base_url": ["http://127.0.0.1:11434"],
            "selected_model": ["fake"],
            "request_timeout": ["12"],
            "max_response_tokens": ["128"],
            "explanation_level": ["beginner"],
        }
        with patch("cli_ui_forge.server.load_ai_settings", return_value=AISettings()):
            parsed = server._settings_from_form(form)
        self.assertEqual(parsed.selected_model, "fake")
        self.assertEqual(parsed.explanation_level, "beginner")

        bad = {**form, "ollama_base_url": ["http://10.0.0.1:11434"]}
        with (
            patch("cli_ui_forge.server.load_ai_settings", return_value=AISettings()),
            self.assertRaises(OllamaEndpointRejected),
        ):
            server._settings_from_form(bad)

    def test_status_and_models_endpoints_return_json(self) -> None:
        handler = CapturedHandler(path="/api/ai/status")
        handler._send_json = types.MethodType(CapturedHandler._send_json, handler)
        with (
            patch("cli_ui_forge.server.load_ai_settings", return_value=AISettings(enable_local_ai=False)),
            patch("cli_ui_forge.server.ollama_status") as status,
        ):
            status.return_value.to_dict.return_value = {
                "service_reachable": False,
                "configured_model": "qwen2.5-coder:1.5b",
            }
            server.Handler.do_GET(handler)  # type: ignore[arg-type]
        self.assertEqual(handler.sent_status, 200)
        self.assertIn("status", handler.sent_payload)

        models_handler = CapturedHandler(path="/api/ai/models")
        models_handler._send_json = types.MethodType(CapturedHandler._send_json, models_handler)
        with (
            patch("cli_ui_forge.server.load_ai_settings", return_value=AISettings(enable_local_ai=False)),
            patch("cli_ui_forge.server.ollama_status") as status,
        ):
            status.return_value.installed_models = ["fake:latest"]
            server.Handler.do_GET(models_handler)  # type: ignore[arg-type]
        self.assertEqual(models_handler.sent_payload["models"], ["fake:latest"])

    def test_chat_and_explain_fallback_status_codes(self) -> None:
        analysis = make_analysis()
        with tempfile.TemporaryDirectory() as temp:
            storage = Storage(Path(temp) / "state.sqlite3")
            server.ANALYSES[analysis.analysis_id] = analysis
            payload = {
                "question": "Which fields are required?",
                "mode": "form_assistant",
                "analysis_id": analysis.analysis_id,
                "project_id": "api-project",
            }
            for path in ("/api/ai/chat", "/api/ai/explain"):
                handler = CapturedHandler(payload, path=path)
                handler._send_json = types.MethodType(CapturedHandler._send_json, handler)
                with (
                    patch("cli_ui_forge.server.get_storage", return_value=storage),
                    patch("cli_ui_forge.server.load_ai_settings", return_value=AISettings(enable_local_ai=False)),
                    patch("cli_ui_forge.server.save_ai_settings", return_value=None),
                ):
                    server.Handler._handle_ai_post(handler, path)  # type: ignore[arg-type]
                self.assertEqual(handler.sent_status, 200)
                self.assertEqual(handler.sent_payload["response_source"], "deterministic_fallback")
                self.assertIn("name", handler.sent_payload["answer"])

    def test_stop_endpoint_and_bad_csrf(self) -> None:
        bad = CapturedHandler({"request_id": "abc"}, csrf=False, path="/api/ai/stop")
        bad._send_json = types.MethodType(CapturedHandler._send_json, bad)
        server.Handler._handle_ai_post(bad, "/api/ai/stop")  # type: ignore[arg-type]
        self.assertEqual(bad.sent_status, 403)

        good = CapturedHandler({"request_id": "abc"}, path="/api/ai/stop")
        good._send_json = types.MethodType(CapturedHandler._send_json, good)
        server.Handler._handle_ai_post(good, "/api/ai/stop")  # type: ignore[arg-type]
        self.assertEqual(good.sent_status, 200)
        self.assertTrue(good.sent_payload["ok"])

    def test_history_delete_endpoint_is_project_scoped(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            storage = Storage(Path(temp) / "state.sqlite3")
            storage.append_history("one", {"question": "one"})
            storage.append_history("two", {"question": "two"})
            handler = CapturedHandler(path="/api/ai/history/one")
            handler._send_json = types.MethodType(CapturedHandler._send_json, handler)
            with patch("cli_ui_forge.server.get_storage", return_value=storage):
                server.Handler.do_DELETE(handler)  # type: ignore[arg-type]
            self.assertEqual(storage.get_history("one"), [])
            self.assertEqual(len(storage.get_history("two")), 1)

    def test_request_validation_limits_and_safe_errors(self) -> None:
        oversized = CapturedHandler(b"{}", path="/api/ai/chat")
        oversized.headers["Content-Length"] = "80001"
        with self.assertRaises(ValueError):
            server.Handler._json(oversized)  # type: ignore[arg-type]

        invalid = CapturedHandler(b"{not json", path="/api/ai/chat")
        invalid._send_json = types.MethodType(CapturedHandler._send_json, invalid)
        server.Handler._handle_ai_post(invalid, "/api/ai/chat")  # type: ignore[arg-type]
        self.assertEqual(invalid.sent_status, 400)
        self.assertNotIn("Traceback", invalid.sent_payload["error"])


if __name__ == "__main__":
    unittest.main()
