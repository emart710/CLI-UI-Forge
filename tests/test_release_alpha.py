from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

from cli_ui_forge import cli
from cli_ui_forge.brain.skills import SkillRegistry, default_skills_root
from cli_ui_forge.storage import Storage
from cli_ui_forge.studio import RepoToAppStudio
from cli_ui_forge.studio.command_adapter import run_command
from cli_ui_forge.studio.schema import validate_capability_schema_payload


ROOT = Path(__file__).resolve().parents[1]
DEMO_CLI = ROOT / "examples" / "demo_cli.py"


class AlphaReleaseTests(unittest.TestCase):
    def test_packaged_builtin_skills_are_available_without_checkout_root(self) -> None:
        skills_root = default_skills_root(Path("/definitely/missing/cli-ui-forge/skills"))

        skills = SkillRegistry(skills_root).list_skills()

        self.assertGreaterEqual(len(skills), 18)
        self.assertTrue(any(skill.skill_id == "release-verification" for skill in skills))

    def test_cli_doctor_json_uses_isolated_state(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            data_dir = Path(temp) / "data"
            output = io.StringIO()
            with (
                patch("cli_ui_forge.server._STORAGE", None),
                patch.dict("os.environ", {"CLI_UI_FORGE_DATA_DIR": str(data_dir), "HOME": temp}),
                redirect_stdout(output),
            ):
                cli.main(["doctor", "--json"])

            payload = json.loads(output.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["brain_database_integrity"], "ok")
            self.assertGreaterEqual(payload["skills"], 18)
            self.assertEqual(payload["studio_schema_version"], 1)
            self.assertEqual(payload["platform_capabilities"]["loopback_default"], True)
            self.assertEqual(payload["platform_capabilities"]["lan_binding_default"], False)
            self.assertIn("process_creation", payload["platform_capabilities"]["capabilities"])

    def test_demo_cli_studio_workflow_exports_runnable_source(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            storage = Storage(root / "state.sqlite3")
            studio = RepoToAppStudio(storage.path, root / "data", storage.brain())

            project = studio.import_source(str(DEMO_CLI))

            schema = validate_capability_schema_payload(cast(dict[str, Any], project["capability_schema"]))
            generated_dir = Path(str(project["generated_source_dir"]))
            runtime_schema = json.loads((generated_dir / "runtime_capability_schema.json").read_text("utf-8"))
            platform_manifest = json.loads((generated_dir / "platform_capability_manifest.json").read_text("utf-8"))
            result = run_command(
                runtime_schema,
                "studio-inspect",
                {"format": "json"},
                allow_execute=True,
                working_directory=generated_dir,
                allowed_roots=[generated_dir],
            )
            build_report = cast(dict[str, Any], project["build_report"])

            self.assertEqual(project["status"], "runnable_exported")
            self.assertEqual(schema.schema_version, "1.0")
            self.assertEqual(platform_manifest["schema_version"], "1.0")
            self.assertEqual(platform_manifest["targets"]["ios"], "companion-hosted")
            self.assertEqual(len(cast(list[dict[str, Any]], project["blueprints"])), 3)
            self.assertEqual(result.exit_code, 0)
            self.assertIn(str(project["project_id"]), result.stdout)
            self.assertTrue(all(item["passed"] for item in build_report["tests"]))
            self.assertTrue((generated_dir / "app.py").is_file())
            self.assertEqual(studio.list_projects()[0]["project_id"], project["project_id"])


if __name__ == "__main__":
    unittest.main()
