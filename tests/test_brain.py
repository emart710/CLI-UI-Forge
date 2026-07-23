from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from cli_ui_forge import cli
from cli_ui_forge.brain.candidates import list_candidates, store_candidate
from cli_ui_forge.brain.embeddings import OptionalEmbeddingBackend
from cli_ui_forge.brain.evaluation import EvaluationService
from cli_ui_forge.brain.events import capture_event
from cli_ui_forge.brain.export import export_to_path, import_from_path
from cli_ui_forge.brain.models import LessonCandidate
from cli_ui_forge.brain.poisoning import assert_promotable, contains_secret
from cli_ui_forge.brain.promotion import PromotionService
from cli_ui_forge.brain.reflection import ReflectionService
from cli_ui_forge.brain.retrieval import HybridRetriever, RetrievalRequest, SemanticRetriever
from cli_ui_forge.brain.snapshots import create_snapshot, restore_snapshot
from cli_ui_forge.brain.skills import SkillRegistry
from cli_ui_forge.storage import Storage


ROOT = Path(__file__).resolve().parents[1]


class BrainTests(unittest.TestCase):
    def test_migration_preserves_v020_tables_and_adds_brain_schema(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            db = Path(temp) / "state.sqlite3"
            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE analyses (id TEXT PRIMARY KEY, payload TEXT NOT NULL, created_at TEXT NOT NULL)")
            conn.execute(
                "INSERT INTO analyses (id, payload, created_at) VALUES ('old', '{\"display_name\":\"Old\"}', datetime('now'))"
            )
            conn.commit()
            conn.close()

            storage = Storage(db)
            brain = storage.brain()
            self.assertEqual(brain.status().schema_version, 3)
            with sqlite3.connect(db) as check:
                row = check.execute("SELECT payload FROM analyses WHERE id = 'old'").fetchone()
                self.assertIsNotNone(row)
                tables = {
                    item[0] for item in check.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')")
                }
            self.assertIn("memory_events", tables)
            self.assertIn("memory_episodes", tables)

    def test_event_capture_redacts_and_deduplicates(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            brain = Storage(Path(temp) / "state.sqlite3").brain()
            first = capture_event(
                brain,
                "execution_failed",
                {"stderr": "token=abc123 password=secret"},
                project_id="project-a",
            )
            second = brain.append_event(
                "execution_failed",
                {"stderr": "token=abc123 password=secret"},
                project_id="project-a",
            )
            self.assertEqual(first.event_id, second.event_id)
            self.assertIn("[REDACTED]", first.payload["stderr"])
            self.assertFalse(contains_secret(first.payload))
            self.assertEqual(brain.status().events, 1)

    def test_episode_search_feedback_and_project_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            brain = Storage(Path(temp) / "state.sqlite3").brain()
            brain.upsert_episode(
                "project-a",
                "demo",
                "fingerprint-a",
                framework="argparse",
                language="python",
                analysis_schema={"fields": [{"name": "output_dir", "kind": "path"}]},
                help_evidence="usage: demo --output-dir DIR",
                outcome="success",
                confirmation_status="confirmed",
                summary="Generated wrapper with output directory picker",
            )
            brain.upsert_episode(
                "project-b",
                "demo",
                "fingerprint-b",
                framework="click",
                language="python",
                help_evidence="unrelated command",
                outcome="failure",
                summary="Other project failure",
            )
            feedback = brain.add_feedback(
                "generated_app_worked", "episode", "fingerprint-a", "worked", project_id="project-a"
            )
            self.assertEqual(feedback.trust_level, "user_confirmed")
            results = HybridRetriever(brain).search(RetrievalRequest("output directory", project_id="project-a"))
            self.assertTrue(results)
            self.assertTrue(all(result.project_id == "project-a" for result in results))

            indexed = brain.rebuild_fts("project-a")
            self.assertGreaterEqual(indexed, 2)
            self.assertEqual(len(brain.list_feedback("project-a")), 1)
            brain.remove_feedback(feedback.feedback_id, project_id="project-a")
            self.assertEqual(brain.list_feedback("project-a"), [])

    def test_reflection_evaluation_promotion_export_and_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            brain = Storage(root / "state.sqlite3").brain()
            for idx in range(2):
                brain.upsert_episode(
                    "project-a",
                    f"demo-{idx}",
                    f"fingerprint-{idx}",
                    framework="argparse",
                    language="python",
                    analysis_schema={
                        "user_corrections": [
                            {"field": "output", "from": "text", "to": "path", "reason": "folder picker"}
                        ]
                    },
                    outcome="success",
                    confirmation_status="confirmed",
                    summary="User corrected output to path",
                )
            candidates = ReflectionService(brain).reflect("project-a")
            self.assertEqual(len(candidates), 1)
            candidate_id = candidates[0].candidate_id
            evaluation = EvaluationService(brain).evaluate(candidate_id)
            self.assertTrue(evaluation.passed)
            fact_id = PromotionService(brain).approve(candidate_id)
            self.assertTrue(fact_id.startswith("fact_"))
            facts = brain.list_facts("project-a")
            self.assertEqual(facts[0]["fact_id"], fact_id)

            snapshot_id = brain.create_snapshot("test")
            self.assertEqual(brain.list_snapshots("project-a"), [])
            self.assertTrue(brain.list_snapshots())
            export_path = export_to_path(brain, root / "brain-export.json", "project-a")
            self.assertTrue(export_path.is_file())
            brain.tombstone("fact", fact_id, "test tombstone", project_id="project-a")
            brain.restore_snapshot(snapshot_id)
            import_from_path(brain, export_path)
            self.assertGreaterEqual(brain.status().episodes, 2)

    def test_semantic_retrieval_degrades_and_fake_backend_contract(self) -> None:
        class FakeSemanticBackend:
            enabled = True
            name = "fake"

            def search(self, repository, request):
                return repository.search(request.query, {"project_id": request.project_id}, limit=request.limit)

        with tempfile.TemporaryDirectory() as temp:
            brain = Storage(Path(temp) / "state.sqlite3").brain()
            brain.upsert_episode(
                "project-a",
                "demo",
                "semantic-fingerprint",
                summary="semantic folder picker evidence",
            )
            disabled = SemanticRetriever(brain).search(RetrievalRequest("folder picker", project_id="project-a"))
            self.assertTrue(disabled)
            self.assertEqual(disabled[0].provenance["semantic_backend"], "disabled")
            fake = SemanticRetriever(brain, FakeSemanticBackend()).search(
                RetrievalRequest("folder picker", project_id="project-a")
            )
            self.assertEqual(fake[0].provenance["semantic_backend"], "fake")
            embedding_status = OptionalEmbeddingBackend(enabled=True, model="fake-local-model").status()
            self.assertEqual(embedding_status.backend, "fastembed")

    def test_memory_poisoning_blocks_untrusted_promotion(self) -> None:
        with self.assertRaises(ValueError):
            assert_promotable("untrusted_application_content", 5, explicit_user_approval=True)
        with self.assertRaises(ValueError):
            assert_promotable("user_confirmed", 1, explicit_user_approval=False)

        candidate = LessonCandidate(
            candidate_id="candidate_secret",
            title="Bad candidate",
            statement="Remember token=abc123",
            candidate_type="semantic_rule",
            scope={},
            supporting_episode_ids=["episode-a"],
            contradicting_episode_ids=[],
            confidence=0.9,
            proposed_change={},
            evidence=[],
            risks=["secret leakage"],
            required_evaluations=["security_regression"],
        )
        with tempfile.TemporaryDirectory() as temp:
            brain = Storage(Path(temp) / "state.sqlite3").brain()
            brain.create_candidate(candidate)
            evaluation = brain.evaluate_candidate(candidate.candidate_id)
            self.assertFalse(evaluation.passed)
            with self.assertRaises(ValueError):
                PromotionService(brain).approve(candidate.candidate_id)

    def test_skill_registry_validates_builtins_and_rejects_unsafe_skill(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            brain = Storage(Path(temp) / "state.sqlite3").brain()
            registry = SkillRegistry(ROOT / "skills", brain)
            skills = registry.register_builtins()
            self.assertEqual(len(skills), 18)
            self.assertIn("argparse-analysis", {skill.skill_id for skill in skills})
            registry.enable("argparse-analysis")
            self.assertGreaterEqual(brain.status().active_skills, 1)
            self.assertTrue(registry.load_skill("argparse-analysis").enabled)
            recommendations = registry.recommend({"framework": "argparse", "language": "python"})
            self.assertTrue(any(item["skill_id"] == "argparse-analysis" for item in recommendations))

            unsafe_root = Path(temp) / "skills"
            unsafe = unsafe_root / "unsafe-skill"
            unsafe.mkdir(parents=True)
            (unsafe / "SKILL.md").write_text("---\nname: unsafe-skill\ndescription: Unsafe skill.\n---\n", "utf-8")
            (unsafe / "skill.json").write_text(
                json.dumps(
                    {
                        "skill_id": "unsafe-skill",
                        "name": "unsafe-skill",
                        "version": "0.1.0",
                        "status": "candidate",
                        "license": "MIT",
                        "permissions": ["execute_without_approval"],
                    }
                ),
                "utf-8",
            )
            with self.assertRaises(ValueError):
                SkillRegistry(unsafe_root).load_skill("unsafe-skill")

            copied = unsafe_root / "argparse-analysis"
            shutil.copytree(ROOT / "skills" / "argparse-analysis", copied)
            copied_manifest = json.loads((copied / "skill.json").read_text("utf-8"))
            copied_manifest["content_hash"] = "wrong"
            (copied / "skill.json").write_text(json.dumps(copied_manifest), "utf-8")
            with self.assertRaises(ValueError):
                SkillRegistry(unsafe_root).load_skill("argparse-analysis")

    def test_cli_brain_and_skills_json_commands(self) -> None:
        def run_cli(args: list[str]) -> str:
            out = StringIO()
            with redirect_stdout(out):
                cli.main(args)
            return out.getvalue()

        with tempfile.TemporaryDirectory() as temp:
            with patch.dict("os.environ", {"CLI_UI_FORGE_DATA_DIR": temp}):
                storage = Storage(Path(temp) / "state.sqlite3")
                brain = storage.brain()
                episode_ids = []
                for idx in range(2):
                    episode = brain.upsert_episode(
                        "project-a",
                        f"demo-{idx}",
                        f"cli-fingerprint-{idx}",
                        framework="argparse",
                        language="python",
                        analysis_schema={
                            "user_corrections": [
                                {"field": "output", "from": "text", "to": "path", "reason": "folder picker"}
                            ]
                        },
                        help_evidence="usage: demo --output PATH",
                        outcome="success",
                        confirmation_status="confirmed",
                        summary="output path evidence",
                    )
                    episode_ids.append(episode.episode_id)
                candidate = LessonCandidate(
                    candidate_id="candidate_cli",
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
                stored = store_candidate(brain, candidate, project_id="project-a")
                self.assertEqual(list_candidates(brain, "project-a")[0]["candidate_id"], stored.candidate_id)

                snapshot_id = create_snapshot(brain, "wrapper")
                restore_snapshot(brain, snapshot_id)

                status = json.loads(run_cli(["brain", "status", "--json"]))
                self.assertEqual(status["schema_version"], 3)

                search = json.loads(run_cli(["brain", "search", "output", "--json"]))
                self.assertTrue(search["results"])
                episodes = json.loads(run_cli(["brain", "episodes", "--project-id", "project-a", "--json"]))
                self.assertEqual(len(episodes["episodes"]), 2)
                candidates = json.loads(run_cli(["brain", "candidates", "--json"]))
                self.assertTrue(candidates["candidates"])
                evaluation = json.loads(run_cli(["brain", "evaluate", "candidate_cli", "--json"]))
                self.assertTrue(evaluation["evaluation"]["passed"])
                self.assertIn("fact_id", run_cli(["brain", "approve", "candidate_cli", "--json"]))

                reject_candidate = LessonCandidate(
                    candidate_id="candidate_cli_reject",
                    title="Reject me",
                    statement="Rejected lessons stay traceable.",
                    candidate_type="semantic_rule",
                    scope={},
                    supporting_episode_ids=episode_ids,
                    contradicting_episode_ids=[],
                    confidence=0.8,
                    proposed_change={},
                    evidence=[],
                    risks=[],
                    required_evaluations=["deterministic_regression"],
                )
                brain.create_candidate(reject_candidate, project_id="project-a")
                self.assertIn("ok", run_cli(["brain", "reject", "candidate_cli_reject", "--json"]))

                export_path = Path(temp) / "cli-export.json"
                exported = json.loads(run_cli(["brain", "export", str(export_path), "--json"]))
                self.assertEqual(exported["path"], str(export_path.resolve()))
                self.assertIn("ok", run_cli(["brain", "import", str(export_path), "--json"]))
                reflected = json.loads(run_cli(["brain", "reflect", "--project-id", "project-a", "--json"]))
                self.assertIn("candidates", reflected)
                snapshot = json.loads(run_cli(["brain", "snapshot", "--json"]))
                self.assertTrue(snapshot["snapshot_id"].startswith("snapshot_"))

                skills = json.loads(run_cli(["skills", "list", "--json"]))
                self.assertEqual(len(skills["skills"]), 18)
                shown = json.loads(run_cli(["skills", "show", "argparse-analysis", "--json"]))
                self.assertEqual(shown["skill"]["skill_id"], "argparse-analysis")
                validated = json.loads(
                    run_cli(["skills", "validate", str(ROOT / "skills" / "argparse-analysis"), "--json"])
                )
                self.assertEqual(validated["skill"]["skill_id"], "argparse-analysis")
                self.assertIn("ok", run_cli(["skills", "enable", "argparse-analysis", "--json"]))
                self.assertIn("ok", run_cli(["skills", "disable", "argparse-analysis", "--json"]))
                tested = json.loads(run_cli(["skills", "test", "argparse-analysis", "--json"]))
                self.assertFalse(tested["executed_scripts"])


if __name__ == "__main__":
    unittest.main()
