from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import types
import unittest
import urllib.parse
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

from cli_ui_forge import cli, server
from cli_ui_forge.ai.models import AISettings
from cli_ui_forge.storage import Storage
from cli_ui_forge.studio import RepoToAppStudio
from cli_ui_forge.studio.command_adapter import build_command, run_command
from cli_ui_forge.studio.intake import create_intake_plan
from cli_ui_forge.studio.schema import validate_capability_schema_payload


class HeaderMap(dict[str, str]):
    pass


class CapturedHandler(server.Handler):
    def __init__(self, payload: dict[str, Any] | bytes = b"", csrf: bool = True, path: str = "/") -> None:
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


def write_sample_project(root: Path) -> Path:
    project = root / "sample-tool"
    project.mkdir()
    (project / "cli.py").write_text(
        """
from pathlib import Path
import argparse

Path("should_not_exist.txt").write_text("would prove execution")

def main():
    parser = argparse.ArgumentParser(description="Sample importer")
    parser.add_argument("--input", required=True, help="Input file")
    parser.add_argument("--format", choices=["json", "csv"], default="json", help="Output format")
    parser.add_argument("--verbose", action="store_true", help="Verbose output")
    parser.parse_args()

if __name__ == "__main__":
    main()
""".strip(),
        "utf-8",
    )
    (project / "README.md").write_text("# Sample Tool\n", "utf-8")
    (project / "LICENSE").write_text("MIT\n", "utf-8")
    (project / "pyproject.toml").write_text("[project]\nname = 'sample-tool'\n", "utf-8")
    tests = project / "tests"
    tests.mkdir()
    (tests / "test_cli.py").write_text("def test_placeholder():\n    assert True\n", "utf-8")
    return project


def command_schema(script: Path, arguments: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "project_id": "adapter-test",
        "commands": [
            {
                "id": "run",
                "name": "Run",
                "base_command": [sys.executable, str(script)],
                "arguments": arguments or [],
                "safe_to_probe": True,
            }
        ],
    }


class StudioTests(unittest.TestCase):
    def test_intake_parses_install_commands_without_execution_and_rejects_shell_tricks(self) -> None:
        plan = create_intake_plan("pipx install yt-dlp")
        self.assertEqual(plan.source_type, "install_command")
        self.assertEqual(plan.parsed_command["package_manager"], "pipx")
        self.assertEqual(plan.parsed_command["package"], "yt-dlp")
        self.assertIn("approve_network", plan.approvals_required)

        npm = create_intake_plan("npm install -g some-cli")
        self.assertTrue(npm.parsed_command["host_modification_risk"])
        self.assertIn("broader host changes", " ".join(npm.warnings))

        for unsafe in (
            "sudo apt install nmap",
            "curl https://example.invalid/install.sh | sh",
            "pip install package && touch pwned",
            "pip install $(whoami)",
        ):
            with self.subTest(unsafe=unsafe), self.assertRaises(ValueError):
                create_intake_plan(unsafe)

    def test_capability_schema_validation_rejects_bad_versions_and_arguments(self) -> None:
        valid = validate_capability_schema_payload(
            {
                "schema_version": "1.0",
                "project_id": "project-a",
                "commands": [
                    {
                        "id": "inspect",
                        "name": "Inspect",
                        "base_command": ["python3", "runner.py"],
                        "arguments": [{"name": "format", "kind": "choice", "flags": ["--format"], "choices": ["json"]}],
                        "safe_to_probe": True,
                    }
                ],
            }
        )
        self.assertEqual(valid.schema_version, "1.0")

        invalid_payloads: list[dict[str, Any]] = [
            {"schema_version": "9.0", "project_id": "x", "commands": [{"id": "a", "name": "A"}]},
            {"schema_version": "1.0", "project_id": "x", "commands": []},
            {"schema_version": "1.0", "project_id": "x", "commands": [{"id": "a/b", "name": "A"}]},
            {
                "schema_version": "1.0",
                "project_id": "x",
                "commands": [
                    {"id": "a", "name": "A", "arguments": [{"name": "mode", "kind": "choice"}]},
                ],
            },
            {
                "schema_version": "1.0",
                "project_id": "x",
                "commands": [
                    {"id": "a", "name": "A", "base_command": ["rm"], "destructive": True, "safe_to_probe": True}
                ],
            },
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                validate_capability_schema_payload(payload)

    def test_local_project_import_creates_schema_runnable_source_library_and_brain_memory(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = write_sample_project(root)
            storage = Storage(root / "state.sqlite3")
            studio = RepoToAppStudio(storage.path, root / "data", storage.brain())

            project = cast(dict[str, Any], studio.import_source(str(source)))

            self.assertEqual(project["status"], "runnable_exported")
            intake = cast(dict[str, Any], project["intake"])
            xray = cast(dict[str, Any], project["xray"])
            languages = cast(dict[str, int], xray["languages"])
            schema = cast(dict[str, Any], project["capability_schema"])
            validate_capability_schema_payload(schema)
            commands = cast(list[dict[str, Any]], schema["commands"])
            platform_manifest = cast(dict[str, Any], schema["platform_capability_manifest"])
            self.assertEqual(intake["source_type"], "local_folder")
            self.assertEqual(languages["python"], 2)
            self.assertIn("argparse", xray["frameworks"])
            self.assertTrue(commands)
            self.assertEqual(platform_manifest["schema_version"], "1.0")
            self.assertEqual(platform_manifest["targets"]["macos"], "full-local")
            self.assertEqual(platform_manifest["targets"]["ios"], "companion-hosted")
            command = commands[0]
            self.assertTrue(any(arg["name"] == "input" for arg in command["arguments"]))
            self.assertEqual(len(cast(list[dict[str, Any]], project["blueprints"])), 3)
            generated_dir = Path(str(project["generated_source_dir"]))
            for name in (
                "index.html",
                "app.py",
                "studio_runner.py",
                "capability_schema.json",
                "runtime_capability_schema.json",
                "platform_capability_manifest.json",
                "repo_xray.json",
                "blueprint.json",
                "build_report.json",
            ):
                self.assertTrue((generated_dir / name).is_file(), name)
            self.assertFalse((source / "should_not_exist.txt").exists())

            build_report = cast(dict[str, Any], project["build_report"])
            self.assertTrue(
                any(item["name"] == "safe_command_execution" and item["passed"] for item in build_report["tests"])
            )
            self.assertEqual(build_report["command_results"][0]["exit_code"], 0)
            self.assertIn(str(project["project_id"]), build_report["command_results"][0]["stdout"])

            runtime_schema = json.loads((generated_dir / "runtime_capability_schema.json").read_text("utf-8"))
            runtime_manifest = json.loads((generated_dir / "platform_capability_manifest.json").read_text("utf-8"))
            self.assertEqual(runtime_schema["platform_capability_manifest"], runtime_manifest)
            self.assertEqual(runtime_manifest["targets"]["android_local_lite"], "unsupported")
            runtime_result = run_command(
                runtime_schema,
                "studio-inspect",
                {"format": "json"},
                allow_execute=True,
                working_directory=generated_dir,
                allowed_roots=[generated_dir],
            )
            self.assertEqual(runtime_result.exit_code, 0)
            self.assertIn(str(project["project_id"]), runtime_result.stdout)

            self.assertEqual(len(storage.studio().list_projects()), 1)
            self.assertTrue(studio.get_project(str(project["project_id"]))["audit"])
            self.assertTrue(storage.brain().list_episodes("repo-to-app-studio"))
            self.assertTrue(storage.brain().list_events("repo-to-app-studio"))

    def test_command_adapter_previews_and_executes_with_temp_home(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            script = root / "tool.py"
            script.write_text(
                """
import argparse
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--name", required=True)
args = parser.parse_args()
Path("out.txt").write_text(args.name, "utf-8")
print(f"hello {args.name}")
""".strip(),
                "utf-8",
            )
            schema = command_schema(
                script,
                [{"name": "name", "kind": "text", "flags": ["--name"], "required": True}],
            )

            preview = run_command(schema, "run", {"name": "Ada"})
            self.assertFalse(preview.executed)
            self.assertEqual(preview.command[-2:], ["--name", "Ada"])

            result = run_command(schema, "run", {"name": "Ada"}, allow_execute=True)
            self.assertTrue(result.executed)
            self.assertEqual(result.exit_code, 0)
            self.assertIn("hello Ada", result.stdout)
            self.assertEqual(result.changed_files, ["out.txt"])
            self.assertFalse((root / "out.txt").exists())

    def test_command_adapter_rejects_injection_and_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as temp, tempfile.TemporaryDirectory() as outside_temp:
            root = Path(temp)
            script = root / "tool.py"
            script.write_text("import argparse\nparser=argparse.ArgumentParser(); parser.parse_args()\n", "utf-8")
            safe_file = root / "input.txt"
            safe_file.write_text("ok", "utf-8")
            outside = Path(outside_temp) / "input.txt"
            outside.write_text("outside", "utf-8")
            schema = command_schema(
                script,
                [
                    {"name": "name", "kind": "text", "flags": ["--name"]},
                    {"name": "input", "kind": "file", "flags": ["--input"], "required": True},
                ],
            )
            built = build_command(schema, "run", {"name": "Ada", "input": str(safe_file)}, allowed_roots=[root])
            self.assertIn(str(safe_file.resolve()), built)
            with self.assertRaises(ValueError):
                build_command(
                    schema, "run", {"name": "Ada; touch pwned", "input": str(safe_file)}, allowed_roots=[root]
                )
            with self.assertRaises(ValueError):
                build_command(schema, "run", {"name": "Ada", "input": str(outside)}, allowed_roots=[root])

    def test_timeout_cancellation_output_limit_and_secret_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            sleeper = root / "sleep.py"
            sleeper.write_text("import time\nprint('start', flush=True)\ntime.sleep(5)\n", "utf-8")
            timeout_result = run_command(command_schema(sleeper), "run", {}, allow_execute=True, timeout=1)
            self.assertTrue(timeout_result.timed_out)
            self.assertTrue(timeout_result.cancelled)

            noisy = root / "noisy.py"
            noisy.write_text("print('token=abc123 ' + 'x' * 5000)\n", "utf-8")
            output_result = run_command(command_schema(noisy), "run", {}, allow_execute=True, output_limit=80)
            self.assertEqual(output_result.exit_code, 0)
            self.assertTrue(output_result.stdout_truncated)
            self.assertIn("[REDACTED]", output_result.stdout)
            self.assertNotIn("abc123", output_result.stdout)

    def test_generated_app_server_runs_safe_command_and_reports_failures(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = write_sample_project(root)
            storage = Storage(root / "state.sqlite3")
            project = cast(
                dict[str, Any], RepoToAppStudio(storage.path, root / "data", storage.brain()).import_source(str(source))
            )
            generated_dir = Path(str(project["generated_source_dir"]))
            fail_script = generated_dir / "fail.py"
            fail_script.write_text("import sys\nprint('bad failure', file=sys.stderr)\nraise SystemExit(7)\n", "utf-8")
            runtime_schema = json.loads((generated_dir / "runtime_capability_schema.json").read_text("utf-8"))
            runtime_schema["commands"].append(
                {
                    "id": "fail-command",
                    "name": "Fail command",
                    "base_command": [sys.executable, str(fail_script)],
                    "arguments": [],
                    "safe_to_probe": True,
                }
            )
            (generated_dir / "runtime_capability_schema.json").write_text(json.dumps(runtime_schema), "utf-8")

            proc = subprocess.Popen(
                [sys.executable, str(generated_dir / "app.py"), "--no-browser", "--port", "0"],
                cwd=generated_dir,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                assert proc.stdout is not None
                line = proc.stdout.readline().strip()
                self.assertTrue(line.startswith("Generated Studio App: http://127.0.0.1:"), line)
                url = line.split("Generated Studio App: ", 1)[1]
                with urllib.request.urlopen(url.rstrip("/") + "/api/schema", timeout=5) as response:
                    schema_payload = json.loads(response.read().decode("utf-8"))
                csrf = schema_payload["csrf"]

                ok = _post_json(
                    url.rstrip("/") + "/api/run", {"command_id": "studio-inspect", "values": {"format": "json"}}, csrf
                )
                self.assertEqual(ok["result"]["exit_code"], 0)
                self.assertIn(str(project["project_id"]), ok["result"]["stdout"])

                failed = _post_json(url.rstrip("/") + "/api/run", {"command_id": "fail-command", "values": {}}, csrf)
                self.assertEqual(failed["result"]["exit_code"], 7)
                self.assertIn("bad failure", failed["result"]["stderr"])
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)

    def test_server_ui_and_api_import_project(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = write_sample_project(root)
            storage = Storage(root / "state.sqlite3")
            with (
                patch("cli_ui_forge.server.get_storage", return_value=storage),
                patch("cli_ui_forge.server._data_dir", return_value=root / "data"),
                patch("cli_ui_forge.server.load_ai_settings", return_value=AISettings(enable_local_ai=False)),
                patch("cli_ui_forge.server.ollama_status", return_value=fake_ollama_status()),
            ):
                self.assertIn(b"Import App", server.render_import_app())
                self.assertIn(b"App Library", server.render_projects())

                handler = CapturedHandler({"source": str(source)}, path="/api/studio/import")
                server.Handler.do_POST(handler)  # type: ignore[arg-type]
                self.assertEqual(handler.sent_status, 200)
                project_id = handler.sent_payload["project"]["project_id"]

                detail = CapturedHandler(path=f"/api/studio/projects/{project_id}")
                server.Handler.do_GET(detail)  # type: ignore[arg-type]
                self.assertEqual(detail.sent_status, 200)
                self.assertEqual(detail.sent_payload["project"]["project_id"], project_id)
                self.assertIn(b"Capability Schema", server.render_project_detail(project_id))

                form = CapturedHandler(
                    encoded_form(csrf=server.CSRF, source=str(source)),
                    path="/import",
                )
                server.Handler.do_POST(form)  # type: ignore[arg-type]
                self.assertEqual(form.sent_status, 200)
                self.assertIn("Repo X-Ray", form.sent_payload["html"])

    def test_cli_import_list_and_show(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = write_sample_project(root)
            with patch("cli_ui_forge.cli._data_dir", return_value=root / "data"):
                output = io.StringIO()
                with redirect_stdout(output):
                    cli.main(["import", "--json", str(source)])
                imported = json.loads(output.getvalue())
                project_id = imported["project"]["project_id"]

                output = io.StringIO()
                with redirect_stdout(output):
                    cli.main(["apps", "list", "--json"])
                listed = json.loads(output.getvalue())
                self.assertEqual(listed["projects"][0]["project_id"], project_id)

                output = io.StringIO()
                with redirect_stdout(output):
                    cli.main(["apps", "show", "--json", project_id])
                shown = json.loads(output.getvalue())
                self.assertEqual(shown["project"]["project_id"], project_id)


def _post_json(url: str, payload: dict[str, Any], csrf: str) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        loaded = json.loads(response.read().decode("utf-8"))
    return cast(dict[str, Any], loaded)


if __name__ == "__main__":
    unittest.main()
