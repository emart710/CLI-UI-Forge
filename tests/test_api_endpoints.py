from __future__ import annotations

import io
import json
import tempfile
import types
import unittest
import urllib.parse
from pathlib import Path
from typing import Any
from unittest.mock import patch

from cli_ui_forge import server
from cli_ui_forge.ai.models import AISettings
from cli_ui_forge.ai.ollama_client import OllamaEndpointRejected
from cli_ui_forge.brain.models import LessonCandidate
from cli_ui_forge.models import Analysis, CliField
from cli_ui_forge.storage import Storage


class HeaderMap(dict[str, str]):
    pass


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


def fake_ollama_status() -> types.SimpleNamespace:
    return types.SimpleNamespace(
        executable_exists=False,
        service_reachable=False,
        configured_model="qwen2.5-coder:1.5b",
        configured_model_available=False,
        installed_models=[],
        to_dict=lambda: {
            "service_reachable": False,
            "configured_model": "qwen2.5-coder:1.5b",
            "configured_model_available": False,
            "installed_models": [],
        },
    )


def encoded_form(**values: str) -> bytes:
    return urllib.parse.urlencode(values).encode("utf-8")


def seed_candidate(storage: Storage, candidate_id: str = "candidate_api") -> str:
    brain = storage.brain()
    episode_ids = []
    for idx in range(2):
        episode = brain.upsert_episode(
            "project-a",
            f"demo-{idx}",
            f"fingerprint-{candidate_id}-{idx}",
            framework="argparse",
            language="python",
            analysis_schema={"fields": [{"name": "output", "kind": "text"}]},
            help_evidence="usage: demo --output PATH",
            outcome="success",
            confirmation_status="confirmed",
            summary="output path evidence",
        )
        episode_ids.append(episode.episode_id)
    candidate = LessonCandidate(
        candidate_id=candidate_id,
        title="Prefer path output",
        statement="Prefer a path widget for output fields.",
        candidate_type="widget_rule",
        scope={"framework": "argparse", "field": "output"},
        supporting_episode_ids=episode_ids,
        contradicting_episode_ids=[],
        confidence=0.8,
        proposed_change={"kind": "widget_mapping"},
        evidence=[],
        risks=[],
        required_evaluations=["deterministic_regression"],
    )
    brain.create_candidate(candidate, project_id="project-a")
    return candidate_id


class CapturedHandler(server.Handler):
    def __init__(self, payload: dict[str, Any] | bytes = b"", csrf: bool = True, path: str = "/api/ai/chat") -> None:
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        self.headers = HeaderMap(  # type: ignore[assignment]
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

    def _send(self, payload: bytes, status: int = 200) -> None:
        self.sent_status = status
        self.sent_payload = {"html": payload.decode("utf-8")}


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
        with (
            patch("cli_ui_forge.server.load_ai_settings", return_value=AISettings(enable_local_ai=False)),
            patch("cli_ui_forge.server.ollama_status") as status,
        ):
            status.return_value.installed_models = ["fake:latest"]
            server.Handler.do_GET(models_handler)  # type: ignore[arg-type]
        self.assertEqual(models_handler.sent_payload["models"], ["fake:latest"])

    def test_brain_pages_api_mutations_and_skill_recommendations(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            storage = Storage(Path(temp) / "state.sqlite3")
            seed_candidate(storage)
            with (
                patch("cli_ui_forge.server.get_storage", return_value=storage),
                patch("cli_ui_forge.server.load_ai_settings", return_value=AISettings(enable_local_ai=False)),
                patch("cli_ui_forge.server.ollama_status", return_value=fake_ollama_status()),
            ):
                self.assertIn(b"Second Brain", server.render_brain_overview())
                self.assertIn(b"Memory search", server.render_brain_search())
                self.assertIn(b"Experience timeline", server.render_brain_timeline())
                self.assertIn(b"Learned patterns", server.render_brain_patterns())
                self.assertIn(b"Skills", server.render_brain_skills())
                self.assertIn(b"argparse-analysis", server.render_brain_skill_detail("argparse-analysis"))
                self.assertIn(b"Skill not found", server.render_brain_skill_detail("bad/skill"))
                self.assertIn(b"Improvement candidates", server.render_brain_candidates("ready"))
                self.assertIn(b"Memory controls", server.render_brain_controls())
                self.assertIn(b"Feedback", server.render_brain_feedback())

                for path, key in (
                    ("/api/brain/status", "schema_version"),
                    ("/api/brain/events?project_id=project-a", "events"),
                    ("/api/brain/episodes?project_id=project-a", "episodes"),
                    ("/api/brain/memories?project_id=project-a", "memories"),
                    ("/api/brain/candidates?project_id=project-a", "candidates"),
                    ("/api/brain/feedback?project_id=project-a", "feedback"),
                    ("/api/brain/snapshots", "snapshots"),
                    ("/api/skills", "skills"),
                    ("/api/skills/argparse-analysis", "skill"),
                    ("/api/skills/recommendations?framework=argparse&language=python", "recommendations"),
                ):
                    handler = CapturedHandler(path=path)
                    server.Handler.do_GET(handler)  # type: ignore[arg-type]
                    self.assertIn(key, handler.sent_payload, path)

                search = CapturedHandler(
                    {"query": "output", "filters": {"project_id": "project-a"}}, path="/api/brain/search"
                )
                server.Handler._handle_brain_or_skill_post(search, "/api/brain/search")  # type: ignore[arg-type]
                self.assertTrue(search.sent_payload["results"])

                feedback = CapturedHandler(
                    {
                        "feedback_type": "generated_app_worked",
                        "target_type": "episode",
                        "target_id": "episode",
                        "rating": "worked",
                        "project_id": "project-a",
                    },
                    path="/api/brain/feedback",
                )
                server.Handler._handle_brain_or_skill_post(feedback, "/api/brain/feedback")  # type: ignore[arg-type]
                self.assertEqual(feedback.sent_status, 200)
                self.assertEqual(feedback.sent_payload["feedback"]["trust_level"], "user_confirmed")

                evaluate = CapturedHandler({}, path="/api/brain/candidates/candidate_api/evaluate")
                server.Handler._handle_brain_or_skill_post(evaluate, "/api/brain/candidates/candidate_api/evaluate")  # type: ignore[arg-type]
                self.assertTrue(evaluate.sent_payload["evaluation"]["passed"])

                approve = CapturedHandler({}, path="/api/brain/candidates/candidate_api/approve")
                server.Handler._handle_brain_or_skill_post(approve, "/api/brain/candidates/candidate_api/approve")  # type: ignore[arg-type]
                self.assertTrue(approve.sent_payload["fact_id"].startswith("fact_"))

                for path in (
                    "/api/brain/rebuild-fts",
                    "/api/brain/snapshot",
                    "/api/brain/export",
                    "/api/skills/argparse-analysis/enable",
                    "/api/skills/argparse-analysis/disable",
                ):
                    handler = CapturedHandler({"project_id": "project-a", "reason": "api"}, path=path)
                    server.Handler._handle_brain_or_skill_post(handler, path)  # type: ignore[arg-type]
                    self.assertEqual(handler.sent_status, 200, path)

                rejected_id = seed_candidate(storage, "candidate_reject")
                reject = CapturedHandler({}, path=f"/api/brain/candidates/{rejected_id}/reject")
                server.Handler._handle_brain_or_skill_post(reject, f"/api/brain/candidates/{rejected_id}/reject")  # type: ignore[arg-type]
                self.assertTrue(reject.sent_payload["ok"])

                more_id = seed_candidate(storage, "candidate_more")
                more = CapturedHandler({}, path=f"/api/brain/candidates/{more_id}/request-more-evidence")
                server.Handler._handle_brain_or_skill_post(
                    more, f"/api/brain/candidates/{more_id}/request-more-evidence"
                )  # type: ignore[arg-type]
                self.assertTrue(more.sent_payload["ok"])

                quarantine_id = seed_candidate(storage, "candidate_quarantine")
                quarantine = CapturedHandler({}, path=f"/api/brain/candidates/{quarantine_id}/quarantine")
                server.Handler._handle_brain_or_skill_post(
                    quarantine, f"/api/brain/candidates/{quarantine_id}/quarantine"
                )  # type: ignore[arg-type]
                self.assertTrue(quarantine.sent_payload["ok"])

                install = CapturedHandler({}, path="/api/skills/install-candidate")
                server.Handler._handle_brain_or_skill_post(install, "/api/skills/install-candidate")  # type: ignore[arg-type]
                self.assertEqual(install.sent_status, 400)

                imported = CapturedHandler(
                    {"export": storage.brain().export_project("project-a")}, path="/api/brain/import"
                )
                server.Handler._handle_brain_or_skill_post(imported, "/api/brain/import")  # type: ignore[arg-type]
                self.assertTrue(imported.sent_payload["ok"])

                bad_import = CapturedHandler({"export": []}, path="/api/brain/import")
                server.Handler._handle_brain_or_skill_post(bad_import, "/api/brain/import")  # type: ignore[arg-type]
                self.assertEqual(bad_import.sent_status, 400)

                bad_csrf = CapturedHandler({}, csrf=False, path="/api/brain/search")
                server.Handler._handle_brain_or_skill_post(bad_csrf, "/api/brain/search")  # type: ignore[arg-type]
                self.assertEqual(bad_csrf.sent_status, 403)

                skills = CapturedHandler(path="/api/skills/recommendations?framework=argparse&language=python")
                server.Handler.do_GET(skills)  # type: ignore[arg-type]
                self.assertTrue(
                    any(item["skill_id"] == "argparse-analysis" for item in skills.sent_payload["recommendations"])
                )

    def test_brain_form_post_controls_and_routes(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            storage = Storage(Path(temp) / "state.sqlite3")
            candidate_id = seed_candidate(storage, "candidate_form")
            with (
                patch("cli_ui_forge.server.get_storage", return_value=storage),
                patch("cli_ui_forge.server.load_ai_settings", return_value=AISettings(enable_local_ai=False)),
                patch("cli_ui_forge.server.ollama_status", return_value=fake_ollama_status()),
            ):
                for path in (
                    "/",
                    "/brain",
                    "/brain/search",
                    "/brain/timeline",
                    "/brain/patterns",
                    "/brain/skills",
                    "/brain/skills/argparse-analysis",
                    "/brain/candidates",
                    "/brain/feedback",
                    "/brain/controls",
                    "/nope",
                ):
                    handler = CapturedHandler(path=path)
                    server.Handler.do_GET(handler)  # type: ignore[arg-type]
                    self.assertIn(handler.sent_status, {200, 404}, path)

                feedback = CapturedHandler(
                    encoded_form(
                        csrf=server.CSRF,
                        feedback_type="helpful",
                        target_type="guide",
                        target_id="answer",
                        rating="helpful",
                        project_id="project-a",
                    ),
                    path="/brain/feedback",
                )
                server.Handler.do_POST(feedback)  # type: ignore[arg-type]
                self.assertEqual(feedback.sent_status, 200)

                evaluate = CapturedHandler(
                    encoded_form(csrf=server.CSRF), path=f"/brain/candidates/{candidate_id}/evaluate"
                )
                server.Handler.do_POST(evaluate)  # type: ignore[arg-type]
                self.assertEqual(evaluate.sent_status, 200)

                approve = CapturedHandler(
                    encoded_form(csrf=server.CSRF), path=f"/brain/candidates/{candidate_id}/approve"
                )
                server.Handler.do_POST(approve)  # type: ignore[arg-type]
                self.assertEqual(approve.sent_status, 200)

                skill_enable = CapturedHandler(
                    encoded_form(csrf=server.CSRF), path="/brain/skills/argparse-analysis/enable"
                )
                server.Handler.do_POST(skill_enable)  # type: ignore[arg-type]
                self.assertEqual(skill_enable.sent_status, 200)

                skill_disable = CapturedHandler(
                    encoded_form(csrf=server.CSRF), path="/brain/skills/argparse-analysis/disable"
                )
                server.Handler.do_POST(skill_disable)  # type: ignore[arg-type]
                self.assertEqual(skill_disable.sent_status, 200)

                snapshot = CapturedHandler(
                    encoded_form(csrf=server.CSRF, reason="form-test"), path="/brain/controls/snapshot"
                )
                server.Handler.do_POST(snapshot)  # type: ignore[arg-type]
                self.assertEqual(snapshot.sent_status, 200)
                snapshot_id = storage.brain().list_snapshots()[0]["snapshot_id"]

                for path, payload in (
                    ("/brain/controls/export", encoded_form(csrf=server.CSRF, project_id="project-a")),
                    (
                        "/brain/controls/import",
                        encoded_form(csrf=server.CSRF, payload=json.dumps(storage.brain().export_project("project-a"))),
                    ),
                    ("/brain/controls/rebuild-fts", encoded_form(csrf=server.CSRF, project_id="project-a")),
                    ("/brain/controls/rebuild-embeddings", encoded_form(csrf=server.CSRF)),
                    ("/brain/controls/disable-semantic", encoded_form(csrf=server.CSRF)),
                    (
                        "/brain/controls/tombstone",
                        encoded_form(csrf=server.CSRF, target_type="fact", target_id="fact-x", reason="test"),
                    ),
                    ("/brain/controls/restore", encoded_form(csrf=server.CSRF, snapshot_id=snapshot_id)),
                ):
                    handler = CapturedHandler(payload, path=path)
                    server.Handler.do_POST(handler)  # type: ignore[arg-type]
                    self.assertEqual(handler.sent_status, 200, path)

                missing_delete = CapturedHandler(
                    encoded_form(csrf=server.CSRF, project_id="project-a"), path="/brain/controls/delete-project"
                )
                server.Handler.do_POST(missing_delete)  # type: ignore[arg-type]
                self.assertEqual(missing_delete.sent_status, 400)

                delete_project = CapturedHandler(
                    encoded_form(csrf=server.CSRF, project_id="project-a", confirm="DELETE"),
                    path="/brain/controls/delete-project",
                )
                server.Handler.do_POST(delete_project)  # type: ignore[arg-type]
                self.assertEqual(delete_project.sent_status, 200)

                bad_form = CapturedHandler(encoded_form(csrf="bad"), path="/brain/search")
                server.Handler.do_POST(bad_form)  # type: ignore[arg-type]
                self.assertEqual(bad_form.sent_status, 403)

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
        server.Handler._handle_ai_post(bad, "/api/ai/stop")  # type: ignore[arg-type]
        self.assertEqual(bad.sent_status, 403)

        good = CapturedHandler({"request_id": "abc"}, path="/api/ai/stop")
        server.Handler._handle_ai_post(good, "/api/ai/stop")  # type: ignore[arg-type]
        self.assertEqual(good.sent_status, 200)
        self.assertTrue(good.sent_payload["ok"])

    def test_history_delete_endpoint_is_project_scoped(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            storage = Storage(Path(temp) / "state.sqlite3")
            storage.append_history("one", {"question": "one"})
            storage.append_history("two", {"question": "two"})
            handler = CapturedHandler(path="/api/ai/history/one")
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
        server.Handler._handle_ai_post(invalid, "/api/ai/chat")  # type: ignore[arg-type]
        self.assertEqual(invalid.sent_status, 400)
        self.assertNotIn("Traceback", invalid.sent_payload["error"])


if __name__ == "__main__":
    unittest.main()
