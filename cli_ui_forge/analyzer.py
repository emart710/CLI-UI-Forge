from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

from .ai import improve_fields, ollama_available
from .help_parser import parse_help
from .models import Analysis
from .safety import classify_command
from .util import reject_shell_syntax


def classify_target(target: str) -> str:
    candidate = target.strip()
    if not candidate:
        return "unsupported-target"
    reject_shell_syntax(candidate)
    if candidate.startswith(("http://", "https://")):
        return "remote-git-repository"
    if " " in candidate and not Path(candidate).exists():
        return "command-with-subcommand"
    expanded = Path(os.path.expanduser(candidate))
    if expanded.suffix == ".py":
        return "python-script"
    if expanded.exists():
        if expanded.is_dir():
            return "local-project"
        return "executable-path"
    first = candidate.split()[0]
    if shutil.which(first):
        return "installed-command"
    if first and not any(ch in first for ch in "/.\\"):
        return "installed-command"
    return "unsupported-target"


def _detect_framework(path: Path | None) -> str:
    if not path or not path.exists():
        return "unknown"
    files: list[Path]
    if path.is_file():
        files = [path]
    else:
        files = list(path.rglob("*.py"))[:300]
    markers = {
        "typer": ("import typer", "from typer"),
        "click": ("import click", "from click"),
        "argparse": ("import argparse", "from argparse"),
        "textual": ("from textual", "import textual"),
    }
    scores = {name: 0 for name in markers}
    for file in files:
        try:
            text = file.read_text("utf-8", errors="ignore")[:200_000]
        except OSError:
            continue
        for name, needles in markers.items():
            if any(needle in text for needle in needles):
                scores[name] += 1
    winner, score = max(scores.items(), key=lambda item: item[1])
    return winner if score else "unknown"


def _project_script(project: Path) -> tuple[list[str], str]:
    pyproject = project / "pyproject.toml"
    if pyproject.exists():
        try:
            data = tomllib.loads(pyproject.read_text("utf-8"))
            scripts = data.get("project", {}).get("scripts", {})
            if scripts:
                name = next(iter(scripts))
                installed = shutil.which(name)
                if installed:
                    return [installed], name
        except (OSError, tomllib.TOMLDecodeError):
            pass
    for filename in ("cli.py", "main.py", "app.py", "__main__.py"):
        candidate = project / filename
        if candidate.is_file():
            return [sys.executable, str(candidate)], project.name
    raise ValueError(
        "Could not find a project entry point. Enter the installed command, a Python CLI file, or a folder containing cli.py/main.py/app.py."
    )


def resolve_target(target: str) -> tuple[list[str], Path | None, str]:
    target = target.strip()
    if not target:
        raise ValueError("Enter an installed command, executable path, Python file, or local project folder.")
    reject_shell_syntax(target)
    expanded = Path(os.path.expanduser(target))
    if expanded.exists():
        resolved = expanded.resolve()
        if resolved.is_dir():
            command, display = _project_script(resolved)
            return command, resolved, display
        if resolved.suffix == ".py":
            return [sys.executable, str(resolved)], resolved.parent, resolved.stem
        if os.access(resolved, os.X_OK):
            return [str(resolved)], resolved.parent, resolved.stem
        raise ValueError(f"The file is not executable: {resolved}")

    tokens = shlex.split(target)
    if not tokens:
        raise ValueError("No command was found.")
    executable = shutil.which(tokens[0])
    if not executable:
        raise ValueError(
            f"Command '{tokens[0]}' is not installed or not on PATH. Install it first, or enter its local path."
        )
    return [executable, *tokens[1:]], None, Path(executable).name


def _capture_help(command: list[str], cwd: Path | None) -> str:
    attempts = ([*command, "--help"], [*command, "-h"])
    best = ""
    for attempt in attempts:
        try:
            result = subprocess.run(
                attempt,
                cwd=str(cwd) if cwd else None,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
                env={**os.environ, "PAGER": "cat", "TERM": "dumb"},
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            best += f"\nHelp attempt failed: {exc}"
            continue
        output = (result.stdout or "") + ("\n" + result.stderr if result.stderr else "")
        if len(output.strip()) > len(best.strip()):
            best = output
        if result.returncode == 0 and output.strip():
            break
    return best.strip() or "No machine-readable help output was returned."


def _license_summary(path: Path | None) -> str:
    if not path:
        return "Installed command; inspect its package metadata before redistribution."
    root = path if path.is_dir() else path.parent
    for name in ("LICENSE", "LICENSE.txt", "LICENSE.md", "COPYING", "COPYING.txt"):
        candidate = root / name
        if candidate.is_file():
            try:
                first = " ".join(candidate.read_text("utf-8", errors="ignore").splitlines()[:5])
            except OSError:
                first = ""
            return f"Found {candidate.name}: {first[:300]}"
    return "No top-level license file was detected. Do not redistribute copied source until its license is reviewed."


def analyze(target: str, use_ai: bool = False, model: str = "qwen2.5-coder:1.5b") -> Analysis:
    command, cwd, display_name = resolve_target(target)
    source_path = cwd or Path(command[0])
    help_text = _capture_help(command, cwd)
    fields = parse_help(help_text)
    warnings = classify_command(command)
    ai_used = False
    if use_ai:
        if ollama_available():
            try:
                fields = improve_fields(help_text, fields, model=model)
                ai_used = True
            except Exception as exc:  # AI is an optional enhancement; deterministic parsing remains usable.
                warnings.append(f"Ollama schema enhancement failed; used deterministic parser instead: {exc}")
        else:
            warnings.append("Ollama is not running, so the deterministic parser was used.")
    return Analysis(
        analysis_id=uuid.uuid4().hex,
        requested_target=target,
        display_name=display_name,
        base_command=command,
        working_directory=str(cwd) if cwd else None,
        framework=_detect_framework(source_path),
        help_text=help_text,
        fields=fields,
        warnings=warnings,
        license_summary=_license_summary(source_path if cwd else None),
        ai_used=ai_used,
    )
