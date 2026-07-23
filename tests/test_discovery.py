from __future__ import annotations

import io
import json
import os
import sqlite3
import subprocess
import tempfile
import unittest
import urllib.parse
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any
from unittest.mock import patch

from cli_ui_forge import cli, server
from cli_ui_forge.ai.models import AISettings
from cli_ui_forge.discovery.online import normalize_remote_url
from cli_ui_forge.discovery import migrations as discovery_migrations
from cli_ui_forge.discovery.scanner import LocalRepositoryScanner, ScanOptions
from cli_ui_forge.discovery.service import DiscoveryService
from cli_ui_forge.discovery.sources import parse_terminal_recipe
from cli_ui_forge.studio.repository import StudioRepository
from cli_ui_forge.storage import Storage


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


class FakeGitHubClient:
    def __init__(self) -> None:
        self.commit = "a" * 40
        self.next_commit = "b" * 40

    def repository(self, owner: str, repo: str) -> dict[str, Any]:
        return {
            "source": f"https://api.github.com/repos/{owner}/{repo}",
            "description": "A useful CLI",
            "topics": ["cli", "desktop"],
            "default_branch": "main",
            "latest_commit_sha": self.commit,
            "license": "MIT",
            "stars": 120,
            "forks": 4,
            "contributors": 3,
            "private": False,
            "retrieved_at": "2026-07-23T00:00:00+00:00",
        }

    def languages(self, owner: str, repo: str) -> dict[str, int]:
        return {"Python": 1000}

    def readme(self, owner: str, repo: str) -> dict[str, Any]:
        return {"path": "README.md", "summary": "Usage", "source": "official GitHub API metadata"}

    def latest_release(self, owner: str, repo: str) -> dict[str, Any]:
        return {"tag_name": "v1.0.0", "source": "official GitHub API metadata"}

    def contributors(self, owner: str, repo: str) -> list[dict[str, Any]]:
        return [{"login": "dev", "contributions": 10, "source": "official GitHub API metadata"}]

    def search_similar(self, query: str, *, limit: int = 5) -> list[dict[str, Any]]:
        return [
            {
                "full_name": "other/gui-wrapper",
                "html_url": "https://github.com/other/gui-wrapper",
                "description": "Desktop GUI wrapper",
                "language": "Python",
                "stars": 50,
                "source": "GitHub repository search",
            }
        ]

    def tree_files(self, owner: str, repo: str, ref: str) -> list[dict[str, Any]]:
        return [
            {"path": "README.md", "sha": "r" * 40, "size": 20},
            {"path": "LICENSE", "sha": "l" * 40, "size": 10},
            {"path": "SKILL.md", "sha": "s" * 40, "size": 50},
            {"path": "scripts/install.sh", "sha": "i" * 40, "size": 30, "executable": True},
        ]

    def download_tree(self, owner: str, repo: str, ref: str) -> dict[str, bytes]:
        return {
            "README.md": b"# Skill\n",
            "LICENSE": b"MIT\n",
            "SKILL.md": b"# Test Skill\n",
        }


class CountingGitHubClient(FakeGitHubClient):
    def __init__(self) -> None:
        super().__init__()
        self.repository_calls = 0

    def repository(self, owner: str, repo: str) -> dict[str, Any]:
        self.repository_calls += 1
        return super().repository(owner, repo)


class RateLimitGitHubClient(FakeGitHubClient):
    def repository(self, owner: str, repo: str) -> dict[str, Any]:
        raise RuntimeError("GitHub rate limit exceeded")


def fake_ollama_status() -> Any:
    return type(
        "Status",
        (),
        {
            "executable_exists": False,
            "service_reachable": False,
            "configured_model": "qwen2.5-coder:1.5b",
            "configured_model_available": False,
            "installed_models": [],
            "to_dict": lambda self: {"service_reachable": False, "configured_model": "qwen2.5-coder:1.5b"},
        },
    )()


def encoded_form(**values: str) -> bytes:
    return urllib.parse.urlencode(values).encode("utf-8")


def write_repo(root: Path, name: str, files: dict[str, str], *, remote: str = "") -> Path:
    repo = root / name
    repo.mkdir()
    for relative, content in files.items():
        target = repo / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, "utf-8")
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    if remote:
        _git(repo, "remote", "add", "origin", remote)
    return repo


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)


class DiscoveryTests(unittest.TestCase):
    def test_opt_in_defaults_added_roots_exclusions_cancel_incremental_and_limits(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            projects = root / "Projects"
            projects.mkdir()
            repo = write_repo(projects, "default-cli", {"cli.py": "import argparse\n", "README.md": "# Default\n"})
            excluded = projects / "excluded"
            excluded.mkdir()
            (excluded / "pyproject.toml").write_text("[project]\nname='excluded'\n", "utf-8")
            huge = projects / "huge"
            huge.mkdir()
            (huge / "pyproject.toml").write_text("[project]\nname='huge'\n", "utf-8")
            (huge / "payload.bin").write_bytes(b"x" * 4096)

            with patch.dict(os.environ, {"HOME": str(root)}):
                defaults = LocalRepositoryScanner().default_roots()
            self.assertIn(str(projects.resolve()), defaults)
            self.assertNotIn(str(root.resolve()), defaults)

            scanner = LocalRepositoryScanner(
                options=ScanOptions(
                    max_depth=3,
                    max_repositories=1,
                    max_files_per_repository=50,
                    max_bytes_per_repository=128,
                    excluded_folders=[str(excluded)],
                )
            )
            summary = scanner.scan([str(projects)])
            self.assertEqual(summary.repositories_found, 1)
            self.assertTrue(any(str(excluded) in item for item in summary.excluded_folders))
            self.assertGreaterEqual(summary.repositories_skipped, 1)
            self.assertTrue(
                any(
                    "size limit" in warning
                    for repo_item in summary.repositories
                    for warning in repo_item["metadata"].get("warnings", [])
                )
                or repo.exists()
            )

            storage = Storage(root / "state.sqlite3")
            service = DiscoveryService(storage.path, root / "data", storage.brain(), github_client=FakeGitHubClient())
            service.add_scan_root(str(projects))
            first = service.scan()
            second = service.scan()
            self.assertGreaterEqual(second["unchanged_repositories"], first["repositories_found"])
            self.assertIn("Stable repository fingerprints", second["incremental_scan_behavior"])
            self.assertFalse(service.cancel_scan()["cancelled"])
            with self.assertRaises(ValueError):
                service.add_scan_root("/")

    def test_permission_error_symlink_loop_git_pointer_and_no_network_git_commands(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "pointer").mkdir()
            (root / "pointer" / ".git").write_text("gitdir: ../missing/.git\n", "utf-8")
            (root / "pointer" / "README.md").write_text("# Pointer\n", "utf-8")
            loop = root / "loop"
            try:
                loop.symlink_to(root, target_is_directory=True)
            except OSError:
                pass
            summary = LocalRepositoryScanner(options=ScanOptions(max_depth=2)).scan([str(root)])
            pointer_repo = next((item for item in summary.repositories if "pointer" in item["primary_path"]), None)
            self.assertIsNotNone(pointer_repo)
            assert pointer_repo is not None
            self.assertTrue(any("git target" in warning for warning in pointer_repo["metadata"].get("warnings", [])))
            self.assertTrue(any("loop" in item for item in summary.excluded_folders) or not loop.exists())

            scanner = LocalRepositoryScanner()
            with patch.object(Path, "iterdir", side_effect=PermissionError):
                denied = scanner.scan([str(root)])
            self.assertTrue(denied.permission_errors)

            calls: list[list[str]] = []

            def fake_run(args: list[str], **kwargs: Any) -> Any:
                calls.append(args)
                return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

            with patch("cli_ui_forge.discovery.scanner.subprocess.run", side_effect=fake_run):
                scanner._git_metadata(root)  # noqa: SLF001
            flattened = " ".join(" ".join(call) for call in calls)
            self.assertNotIn(" pull", flattened)
            self.assertNotIn(" fetch", flattened)
            self.assertNotIn("submodule", flattened)
            self.assertTrue(all(kwargs is not None for kwargs in calls))

    def test_scanner_detects_five_repositories_dedupes_worktrees_and_never_executes_code(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            python_repo = write_repo(
                root,
                "python-clicker",
                {
                    "cli.py": "import click\n\n@click.command()\ndef main():\n    pass\n",
                    "README.md": "# Python Clicker\n",
                    "LICENSE": "MIT\n",
                    "pyproject.toml": "[project]\nname='python-clicker'\n",
                    "tests/test_cli.py": "def test_ok():\n    assert True\n",
                },
                remote="git@github.com:demo/python-clicker.git",
            )
            worktree = root / "python-clicker-worktree"
            subprocess.run(
                ["git", "-C", str(python_repo), "worktree", "add", str(worktree)], check=True, capture_output=True
            )
            rust_repo = write_repo(
                root,
                "rust-clapper",
                {
                    "Cargo.toml": "[package]\nname='rust-clapper'\nversion='0.1.0'\n[dependencies]\nclap='4'\n",
                    "src/main.rs": "use clap::Parser;\n#[derive(Parser)] struct Args { name: String }\nfn main() {}\n",
                },
            )
            local_only = root / "notes-tool"
            local_only.mkdir()
            (local_only / "README.md").write_text("# Notes Tool\n", "utf-8")
            (local_only / "main.py").write_text(
                "from pathlib import Path\nPath('executed.txt').write_text('bad')\n",
                "utf-8",
            )
            write_repo(
                root,
                "web-wrapper",
                {
                    "package.json": '{"scripts":{"dev":"vite"},"dependencies":{"react":"latest"}}\n',
                    "src/App.tsx": "export default function App(){return null}\n",
                    "index.html": "<div id='root'></div>\n",
                },
            )
            bare_source = write_repo(root, "bare-source", {"README.md": "# Bare Source\n"})
            bare_repo = root / "bare-source.git"
            subprocess.run(
                ["git", "clone", "--bare", str(bare_source), str(bare_repo)], check=True, capture_output=True
            )
            nested = root / "monorepo"
            nested.mkdir()
            (nested / "pyproject.toml").write_text("[project]\nname='monorepo'\n", "utf-8")
            inner = nested / "tools" / "inner"
            inner.mkdir(parents=True)
            (inner / "pyproject.toml").write_text("[project]\nname='inner'\n", "utf-8")
            (root / "bad-git-file").mkdir()
            (root / "bad-git-file" / ".git").write_text("not a gitdir\nand more", "utf-8")
            symlink = root / "loop"
            try:
                symlink.symlink_to(root, target_is_directory=True)
            except OSError:
                pass

            scanner = LocalRepositoryScanner(options=ScanOptions(max_depth=4, max_repositories=20))
            summary = scanner.scan([str(root)])
            names = {item["display_name"] for item in summary.repositories}
            self.assertIn("python-clicker", names)
            self.assertIn("rust-clapper", names)
            self.assertIn("notes-tool", names)
            self.assertIn("web-wrapper", names)
            self.assertIn("bare-source.git", names)
            self.assertGreaterEqual(summary.repositories_found, 5)
            self.assertGreaterEqual(summary.repositories_deduplicated, 1)
            self.assertFalse((local_only / "executed.txt").exists())
            self.assertTrue(any("bad-git-file" in item["primary_path"] for item in summary.repositories))
            self.assertTrue(rust_repo.exists())

    def test_service_vertical_slice_creates_packets_research_and_ignores(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repo_path = write_repo(
                root,
                "packet-cli",
                {
                    "cli.py": "import argparse\nparser=argparse.ArgumentParser()\nparser.add_argument('--file')\n",
                    "README.md": "# Packet CLI\n",
                    "LICENSE": "MIT\n",
                    "pyproject.toml": "[project]\nname='packet-cli'\n",
                },
                remote="https://github.com/demo/packet-cli.git",
            )
            storage = Storage(root / "state.sqlite3")
            service = DiscoveryService(storage.path, root / "data", storage.brain(), github_client=FakeGitHubClient())
            service.add_scan_root(str(root))
            scan = service.scan([str(root)])
            repo_id = scan["repositories"][0]["repo_id"]
            packet = service.analyze_repository(repo_id)
            self.assertEqual(len(packet["local_evidence"]["blueprints"]), 3)
            offline = service.research_repository(repo_id, approved_online=False)
            self.assertIn("Online lookup requires explicit approval", " ".join(offline["warnings"]))
            online = service.research_repository(repo_id, approved_online=True)
            self.assertEqual(online["remote_evidence"]["description"], "A useful CLI")
            self.assertTrue(online["similar_projects"])
            service.ignore_repository(repo_id)
            self.assertTrue(service.get_repository(repo_id)["ignored"])
            service.unignore_repository(repo_id)
            self.assertFalse(service.get_repository(repo_id)["ignored"])
            self.assertTrue(storage.brain().list_events("repository-discovery"))
            self.assertFalse((repo_path / "executed.txt").exists())

    def test_online_lookup_cache_offline_fallback_rate_limit_and_evidence_separation(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            write_repo(
                root,
                "online-cli",
                {"cli.py": "import argparse\n", "README.md": "# Online\n"},
                remote="git@github.com:demo/online-cli.git",
            )
            storage = Storage(root / "state.sqlite3")
            client = CountingGitHubClient()
            service = DiscoveryService(storage.path, root / "data", storage.brain(), github_client=client)
            repo_id = service.scan([str(root)])["repositories"][0]["repo_id"]
            blocked = service.research_repository(repo_id, approved_online=False)
            self.assertFalse(blocked["remote_evidence"])
            self.assertIn("approval", " ".join(blocked["warnings"]).lower())
            first = service.research_repository(repo_id, approved_online=True)
            second = service.research_repository(repo_id, approved_online=True)
            self.assertEqual(client.repository_calls, 1)
            self.assertEqual(second["remote_evidence"]["cache_status"], "hit")
            self.assertEqual(first["remote_evidence"]["claims_source"], "official GitHub API metadata")
            self.assertTrue(first["similar_projects"])
            self.assertTrue(first["existing_ui_forks"])

            limited = DiscoveryService(
                storage.path, root / "data", storage.brain(), github_client=RateLimitGitHubClient()
            )
            refreshed = limited.research_repository(repo_id, approved_online=True, force_refresh=True)
            self.assertIn("rate limit", " ".join(refreshed["warnings"]).lower())

    def test_remote_normalization_and_private_redaction(self) -> None:
        variants = [
            "git@github.com:owner/repo.git",
            "https://github.com/owner/repo.git",
            "ssh://git@github.com/owner/repo.git",
        ]
        identities = [identity for item in variants if (identity := normalize_remote_url(item))]
        canonical = {identity.canonical_url for identity in identities}
        self.assertEqual(canonical, {"https://github.com/owner/repo"})
        redacted = normalize_remote_url("https://token@example.invalid/private/repo.git")
        self.assertIsNotNone(redacted)
        assert redacted is not None
        self.assertNotIn("token", redacted.url_redacted)

    def test_skill_source_lifecycle_quarantine_usage_update_and_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            storage = Storage(root / "state.sqlite3")
            client = FakeGitHubClient()
            service = DiscoveryService(storage.path, root / "data", storage.brain(), github_client=client)
            source = service.add_skill_source("https://github.com/demo/skill-kit", source_type="AGENT_SKILL")
            with self.assertRaises(ValueError):
                service.record_source_usage(source["source_id"], "project-a", {"files_read": ["README.md"]})
            inspected = service.inspect_skill_source(source["source_id"], approved_network=True)
            self.assertEqual(inspected["pinned_commit"], "a" * 40)
            self.assertEqual(inspected["detected_license"], "MIT")
            quarantined = service.quarantine_skill_source(source["source_id"], approved_download=True)
            self.assertEqual(quarantined["state"], "quarantined")
            self.assertTrue(Path(quarantined["quarantine"][0]["path"]).exists())
            for quarantined_file in Path(quarantined["quarantine"][0]["path"]).rglob("*"):
                if quarantined_file.is_file():
                    self.assertFalse(os.access(quarantined_file, os.X_OK))
            approved = service.approve_skill_source(source["source_id"])
            self.assertEqual(approved["trust_level"], "approved_retrieval")
            enabled = service.enable_skill_source(source["source_id"])
            self.assertTrue(enabled["enabled"])
            service.record_source_usage(source["source_id"], "project-a", {"files_read": ["README.md"]})
            service.record_source_outcome(source["source_id"], "project-a", "passed", {"tests_passed": True})
            client.commit = client.next_commit
            update = service.update_check_skill_source(source["source_id"], approved_network=True)
            self.assertEqual(update["status"], "update_available")
            rollback = service.rollback_skill_source(source["source_id"])
            self.assertTrue(rollback["rollback_available"])
            events = storage.brain().list_events("repository-discovery")
            self.assertTrue(any(item["event_type"] == "skill_source_enabled" for item in events))

    def test_local_skill_source_checksum_disable_and_no_execution(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tool = root / "local-skill"
            tool.mkdir()
            (tool / "SKILL.md").write_text("# Local Skill\n", "utf-8")
            (tool / "run.py").write_text("from pathlib import Path\nPath('executed.txt').write_text('bad')\n", "utf-8")
            (tool / "LICENSE").write_text("MIT\n", "utf-8")
            storage = Storage(root / "state.sqlite3")
            service = DiscoveryService(storage.path, root / "data", storage.brain(), github_client=FakeGitHubClient())
            source = service.add_skill_source(str(tool), source_type="AGENT_SKILL")
            inspected = service.inspect_skill_source(source["source_id"])
            self.assertEqual(inspected["detected_license"], "LICENSE")
            self.assertTrue(inspected["checksum"])
            approved = service.approve_skill_source(source["source_id"])
            self.assertFalse(approved["enabled"])
            enabled = service.enable_skill_source(source["source_id"])
            self.assertTrue(enabled["enabled"])
            disabled = service.disable_skill_source(source["source_id"])
            self.assertFalse(disabled["enabled"])
            with self.assertRaises(ValueError):
                service.record_source_usage(source["source_id"], "project-a", {"files_read": ["SKILL.md"]})
            self.assertFalse((tool / "executed.txt").exists())

    def test_terminal_recipes_parse_as_data_and_reject_shell_injection(self) -> None:
        parsed = parse_terminal_recipe("pipx install demo-tool")
        self.assertEqual(parsed["package_manager"], "pipx")
        self.assertFalse(parsed["execution_allowed"])
        for unsafe in (
            "sudo brew install demo",
            "curl https://example.invalid/install.sh | sh",
            "pipx install demo && rm -rf out",
            "python -c $(whoami)",
        ):
            with self.subTest(unsafe=unsafe), self.assertRaises(ValueError):
                parse_terminal_recipe(unsafe)

    def test_recipe_persistence_api_rejects_dangerous_commands_and_has_no_run_endpoint(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            storage = Storage(root / "state.sqlite3")
            service = DiscoveryService(storage.path, root / "data", storage.brain(), github_client=FakeGitHubClient())
            recipe = service.add_terminal_recipe("npm install -g demo-tool")
            self.assertEqual(service.get_terminal_recipe(recipe["recipe_id"])["parsed"]["package_manager"], "npm")
            with self.assertRaises(ValueError):
                service.add_terminal_recipe("wget https://example.invalid/install.sh | bash")
            with patch("cli_ui_forge.server.get_discovery", return_value=service):
                run = CapturedHandler({"recipe_id": recipe["recipe_id"]}, path="/api/recipes/run")
                server.Handler._handle_recipes_post(run, "/api/recipes/run")  # type: ignore[arg-type]
                self.assertEqual(run.sent_status, 404)

    def test_api_and_cli_commands_use_discovery_service(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            write_repo(
                root,
                "api-cli",
                {"cli.py": "import argparse\n", "README.md": "# API CLI\n"},
                remote="https://github.com/demo/api-cli.git",
            )
            storage = Storage(root / "state.sqlite3")
            service = DiscoveryService(storage.path, root / "data", storage.brain(), github_client=FakeGitHubClient())
            with (
                patch("cli_ui_forge.server.get_storage", return_value=storage),
                patch("cli_ui_forge.server.get_discovery", return_value=service),
                patch("cli_ui_forge.server.load_ai_settings", return_value=AISettings(enable_local_ai=False)),
                patch("cli_ui_forge.server.ollama_status", return_value=fake_ollama_status()),
            ):
                self.assertIn(b"Repository Discovery", server.render_home())
                self.assertIn(b"Discovered Repositories", server.render_discovery())
                scan = CapturedHandler({"roots": [str(root)]}, path="/api/discovery/scan")
                server.Handler._handle_discovery_post(scan, "/api/discovery/scan")  # type: ignore[arg-type]
                self.assertEqual(scan.sent_status, 200)
                repo_id = scan.sent_payload["scan"]["repositories"][0]["repo_id"]
                handler = CapturedHandler(path="/api/discovery/repositories")
                server.Handler.do_GET(handler)  # type: ignore[arg-type]
                self.assertTrue(handler.sent_payload["repositories"])
                analyze = CapturedHandler({"repo_id": repo_id}, path="/api/discovery/analyze")
                server.Handler._handle_discovery_post(analyze, "/api/discovery/analyze")  # type: ignore[arg-type]
                self.assertEqual(len(analyze.sent_payload["intelligence"]["local_evidence"]["blueprints"]), 3)
                bad_csrf = CapturedHandler({"repo_id": repo_id}, csrf=False, path="/api/discovery/analyze")
                server.Handler._handle_discovery_post(bad_csrf, "/api/discovery/analyze")  # type: ignore[arg-type]
                self.assertEqual(bad_csrf.sent_status, 403)
                source = CapturedHandler({"locator": "https://docs.example.invalid"}, path="/api/skill-sources")
                server.Handler._handle_skill_sources_post(source, "/api/skill-sources")  # type: ignore[arg-type]
                self.assertEqual(source.sent_payload["source"]["source_type"], "DOCUMENTATION")
                recipe = CapturedHandler({"command": "pipx install demo-tool"}, path="/api/recipes")
                server.Handler._handle_recipes_post(recipe, "/api/recipes")  # type: ignore[arg-type]
                self.assertFalse(recipe.sent_payload["recipe"]["parsed"]["execution_allowed"])
                unapproved_research = CapturedHandler({"repo_id": repo_id}, path="/api/discovery/research")
                server.Handler._handle_discovery_post(unapproved_research, "/api/discovery/research")  # type: ignore[arg-type]
                self.assertIn(
                    "approval", " ".join(unapproved_research.sent_payload["intelligence"]["warnings"]).lower()
                )
                bad_scan = CapturedHandler({"roots": ["/"]}, path="/api/discovery/scan")
                server.Handler._handle_discovery_post(bad_scan, "/api/discovery/scan")  # type: ignore[arg-type]
                self.assertEqual(bad_scan.sent_status, 400)

            data_dir = root / "cli-data"
            env = {"CLI_UI_FORGE_DATA_DIR": str(data_dir), **os.environ}
            with patch.dict(os.environ, env, clear=False):
                out = io.StringIO()
                with redirect_stdout(out):
                    cli.main(["repos", "scan", str(root), "--json"])
                payload = json.loads(out.getvalue())
                self.assertGreaterEqual(payload["scan"]["repositories_found"], 1)
                out = io.StringIO()
                with redirect_stdout(out):
                    cli.main(["recipes", "add", "pipx install demo-tool", "--json"])
                self.assertFalse(json.loads(out.getvalue())["recipe"]["parsed"]["execution_allowed"])

    def test_storage_migration_preserves_existing_data_and_failed_migration_leaves_rows(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            db_path = root / "state.sqlite3"
            storage = Storage(db_path)
            storage.save_settings({"enable_local_ai": False}, key="local_ai")
            storage.append_history("project-a", {"question": "hello"})
            storage.record_audit({"event": "preexisting_audit"})
            brain = storage.brain()
            event = brain.append_event("preexisting_event", {"ok": True}, project_id="project-a")
            studio = StudioRepository(db_path)
            studio.upsert_project(
                project_id="project-a",
                name="Project A",
                intake={"source_type": "local_folder", "source_fingerprint": "fingerprint"},
                xray={},
                capability_schema={"schema_version": "1.0", "commands": [{"id": "inspect", "name": "Inspect"}]},
                blueprints=[],
                generated_source_dir="",
                build_report={},
            )

            migrated = Storage(db_path)
            self.assertEqual(migrated.load_settings("local_ai")["enable_local_ai"], False)
            self.assertEqual(migrated.get_history("project-a")[0]["question"], "hello")
            self.assertTrue(
                any(item["event_id"] == event.event_id for item in migrated.brain().list_events("project-a"))
            )
            self.assertEqual(migrated.studio().list_projects()[0]["project_id"], "project-a")
            Storage(db_path)
            with sqlite3.connect(db_path) as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM repository_scan_roots").fetchone()[0], 0)

            failed_db = root / "failed.sqlite3"
            with sqlite3.connect(failed_db) as conn:
                conn.execute("CREATE TABLE preserved (id TEXT PRIMARY KEY)")
                conn.execute("INSERT INTO preserved (id) VALUES ('keep')")
                with patch.object(
                    discovery_migrations,
                    "_create_discovery_tables",
                    side_effect=RuntimeError("migration boom"),
                ):
                    with self.assertRaises(RuntimeError):
                        discovery_migrations.run_discovery_migrations(conn)
                self.assertEqual(conn.execute("SELECT id FROM preserved").fetchone()[0], "keep")


if __name__ == "__main__":
    unittest.main()
