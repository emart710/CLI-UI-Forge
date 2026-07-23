from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class InstallerTests(unittest.TestCase):
    def test_installer_copies_only_runtime_files_and_preserves_user_state(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "source"
            home = base / "home"
            xdg_data = base / "xdg"
            desktop = home / "Desktop"
            desktop.mkdir(parents=True)
            _copy_source_fixture(source)
            _add_excluded_source_files(source)

            env = {
                **os.environ,
                "HOME": str(home),
                "XDG_DATA_HOME": str(xdg_data),
                "XDG_DESKTOP_DIR": str(desktop),
            }
            subprocess.run([str(source / "install.sh")], env=env, check=True, capture_output=True, text=True)

            install_dir = xdg_data / "cli-ui-forge"
            self.assertTrue((install_dir / "run.py").is_file())
            self.assertTrue((install_dir / "run.sh").is_file())
            self.assertTrue((install_dir / "cli_ui_forge" / "server.py").is_file())
            self.assertTrue((install_dir / "cli_ui_forge" / "ai" / "provider.py").is_file())
            self.assertTrue((install_dir / "docs" / "LOCAL_AI_GUIDE.md").is_file())
            self.assertTrue((install_dir / "skills" / "argparse-analysis" / "SKILL.md").is_file())
            self.assertTrue((xdg_data / "applications" / "cli-ui-forge.desktop").is_file())
            self.assertTrue((desktop / "CLI-UI-Forge.desktop").is_file())

            for rel in (
                ".git",
                ".venv",
                "__pycache__",
                ".pytest_cache",
                ".mypy_cache",
                ".ruff_cache",
                ".coverage",
                "coverage.xml",
                "htmlcov",
                "dist",
                "tests",
                "logs",
                ".DS_Store",
                "state.sqlite3",
                "local_ai_settings.json",
                "temporary.tmp",
                "generated",
                "cli_ui_forge/__pycache__",
                "docs/.DS_Store",
                "docs/notes.tmp",
            ):
                self.assertFalse((install_dir / rel).exists(), rel)

            generated = install_dir / "generated" / "demo" / "keep.txt"
            generated.parent.mkdir(parents=True)
            generated.write_text("keep generated app", "utf-8")
            generated_cache = install_dir / "generated" / "demo" / "__pycache__" / "keep.pyc"
            generated_cache.parent.mkdir(parents=True)
            generated_cache.write_text("keep generated app cache", "utf-8")
            settings = install_dir / "local_ai_settings.json"
            settings.write_text('{"selected_model":"local"}', "utf-8")
            state = install_dir / "state.sqlite3"
            state.write_text("sqlite placeholder", "utf-8")
            _add_stale_installed_artifacts(install_dir)

            subprocess.run([str(source / "install.sh")], env=env, check=True, capture_output=True, text=True)
            self.assertEqual(generated.read_text("utf-8"), "keep generated app")
            self.assertEqual(generated_cache.read_text("utf-8"), "keep generated app cache")
            self.assertEqual(settings.read_text("utf-8"), '{"selected_model":"local"}')
            self.assertEqual(state.read_text("utf-8"), "sqlite placeholder")

            for rel in (
                ".git",
                ".venv",
                "__pycache__",
                ".pytest_cache",
                ".mypy_cache",
                ".ruff_cache",
                ".coverage",
                "coverage.xml",
                "htmlcov",
                "dist",
                "tests",
                "logs",
                ".DS_Store",
                "debug.sqlite",
                "debug.sqlite3",
                "temporary.tmp",
            ):
                self.assertFalse((install_dir / rel).exists(), rel)


def _copy_source_fixture(target: Path) -> None:
    target.mkdir()
    for rel in (
        "README.md",
        "LICENSE",
        "THIRD_PARTY_NOTICES.md",
        "SECURITY.md",
        "CONTRIBUTING.md",
        "CHANGELOG.md",
        "pyproject.toml",
        "run.py",
        "run.sh",
        "install.sh",
        "uninstall.sh",
        "doctor.sh",
        "portable.sh",
    ):
        shutil.copy2(ROOT / rel, target / rel)
    shutil.copytree(ROOT / "cli_ui_forge", target / "cli_ui_forge")
    shutil.copytree(ROOT / "docs", target / "docs")
    shutil.copytree(ROOT / "skills", target / "skills")


def _add_excluded_source_files(source: Path) -> None:
    for directory in (
        ".git",
        ".venv",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "htmlcov",
        "dist",
        "tests",
        "logs",
        "generated",
        "cli_ui_forge/__pycache__",
    ):
        (source / directory).mkdir(parents=True, exist_ok=True)
    for rel in (
        ".coverage",
        "coverage.xml",
        ".DS_Store",
        "state.sqlite3",
        "state.sqlite",
        "local_ai_settings.json",
        "temporary.tmp",
        "logs/app.log",
        "cli_ui_forge/__pycache__/server.pyc",
        "docs/.DS_Store",
        "docs/notes.tmp",
    ):
        path = source / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("excluded", "utf-8")


def _add_stale_installed_artifacts(install_dir: Path) -> None:
    for directory in (
        ".git",
        ".venv",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "htmlcov",
        "dist",
        "tests",
        "logs",
    ):
        (install_dir / directory).mkdir(parents=True)
    for rel in (
        ".coverage",
        "coverage.xml",
        ".DS_Store",
        "debug.sqlite",
        "debug.sqlite3",
        "temporary.tmp",
        "__pycache__/run.pyc",
        "logs/app.log",
        "tests/test_old.py",
    ):
        path = install_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("stale", "utf-8")


if __name__ == "__main__":
    unittest.main()
