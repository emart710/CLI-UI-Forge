from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

from cli_ui_forge.util import slugify

from .models import AppCapabilitySchema, CapabilityArgument, CapabilityCommand, IntakePlan, RepoXrayReport

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".mypy_cache", ".pytest_cache"}


def analyze_intake(plan: IntakePlan, project_id: str) -> tuple[RepoXrayReport, AppCapabilitySchema]:
    path = (
        Path(plan.normalized_source)
        if plan.source_type.startswith("local_") or plan.source_type.endswith("_script")
        else None
    )
    report = _xray_path(path, project_id) if path and path.exists() else _xray_nonlocal(plan, project_id)
    schema = _capability_schema(plan, report, project_id)
    return report, schema


def _xray_path(path: Path, project_id: str) -> RepoXrayReport:
    files = _files(path)
    languages = _languages(files)
    entrypoints = _entrypoints(path, files)
    return RepoXrayReport(
        project_id=project_id,
        languages=languages,
        frameworks=_frameworks(files),
        package_managers=_package_managers(files),
        entrypoints=entrypoints,
        config_files=[
            _rel(path, item)
            for item in files
            if item.name in {"pyproject.toml", "package.json", "Cargo.toml", "go.mod", ".env.example"}
        ],
        tests=[_rel(path, item) for item in files if "test" in item.name.lower() or "tests" in item.parts],
        docs=[_rel(path, item) for item in files if item.name.lower() in {"readme.md", "readme.rst", "docs.md"}],
        existing_ui=[
            _rel(path, item)
            for item in files
            if item.name in {"index.html", "vite.config.ts", "vite.config.js"} or item.suffix in {".tsx", ".jsx"}
        ],
        risks=_risks(files),
        license_summary=_license_summary(path),
        file_count=len(files),
        analysis_notes=[
            "Repository X-Ray used deterministic file and AST inspection only; no imported code was executed."
        ],
    )


def _xray_nonlocal(plan: IntakePlan, project_id: str) -> RepoXrayReport:
    notes = ["Source was parsed but not imported; network, package installation, and help probing require approval."]
    return RepoXrayReport(
        project_id=project_id,
        languages=plan.language_summary,
        package_managers=[plan.parsed_command.get("package_manager", "")] if plan.parsed_command else [],
        entrypoints=[
            {
                "id": "install-plan",
                "name": plan.parsed_command.get("package") or plan.normalized_source,
                "kind": plan.source_type,
                "safe_to_probe": False,
            }
        ],
        risks=plan.warnings,
        license_summary=plan.license_status,
        file_count=plan.imported_file_count,
        analysis_notes=notes,
    )


def _capability_schema(plan: IntakePlan, report: RepoXrayReport, project_id: str) -> AppCapabilitySchema:
    commands: list[CapabilityCommand] = []
    if plan.source_type == "install_command":
        commands.append(
            CapabilityCommand(
                id="review-install-plan",
                name="review install plan",
                description="Review the parsed installation plan without executing it.",
                base_command=[],
                safe_to_probe=False,
                arguments=[
                    CapabilityArgument(
                        name="package", kind="text", required=True, default=plan.parsed_command.get("package")
                    ),
                    CapabilityArgument(
                        name="package_manager", kind="choice", choices=[plan.parsed_command.get("package_manager", "")]
                    ),
                ],
            )
        )
    for entrypoint in report.entrypoints:
        command_id = slugify(str(entrypoint.get("name") or entrypoint.get("id") or "command"))
        args = [
            CapabilityArgument(**arg)
            for arg in entrypoint.get("arguments", [])
            if isinstance(arg, dict) and isinstance(arg.get("name"), str)
        ]
        commands.append(
            CapabilityCommand(
                id=command_id,
                name=str(entrypoint.get("name") or command_id),
                description=str(entrypoint.get("description") or "Detected local entrypoint"),
                base_command=[str(item) for item in entrypoint.get("base_command", []) if isinstance(item, str)],
                arguments=args,
                long_running=bool(entrypoint.get("long_running", False)),
                destructive=bool(entrypoint.get("destructive", False)),
                safe_to_probe=bool(entrypoint.get("safe_to_probe", False)),
            )
        )
    if not commands:
        commands.append(
            CapabilityCommand(
                id="inspect-source",
                name="inspect source",
                description="Read-only imported source inspection; no execution has been approved.",
                safe_to_probe=False,
            )
        )
    return AppCapabilitySchema(
        schema_version="1.0",
        project_id=project_id,
        commands=commands,
        environment_variables=[],
        permissions=list(dict.fromkeys(plan.approvals_required)),
        outputs=[{"kind": "text", "name": "stdout", "description": "Captured output after sandbox execution approval"}],
        risks=[*plan.warnings, *report.risks],
    )


def _files(path: Path) -> list[Path]:
    if path.is_file():
        return [path]
    result: list[Path] = []
    for child in path.rglob("*"):
        if len(result) >= 5000:
            break
        if child.is_file() and not any(part in SKIP_DIRS for part in child.parts):
            result.append(child)
    return result


def _languages(files: list[Path]) -> dict[str, int]:
    mapping = {
        ".py": "python",
        ".js": "javascript",
        ".ts": "typescript",
        ".tsx": "typescript",
        ".jsx": "javascript",
        ".rs": "rust",
        ".go": "go",
        ".java": "java",
        ".rb": "ruby",
        ".php": "php",
        ".sh": "shell",
        ".html": "html",
    }
    result: dict[str, int] = {}
    for file in files:
        language = mapping.get(file.suffix.lower())
        if language:
            result[language] = result.get(language, 0) + 1
    return result


def _frameworks(files: list[Path]) -> list[str]:
    markers = {
        "argparse": ("import argparse", "from argparse"),
        "click": ("import click", "from click"),
        "typer": ("import typer", "from typer"),
        "fastapi": ("from fastapi", "import fastapi"),
        "flask": ("from flask", "import flask"),
        "react": ("react", "vite"),
    }
    found: set[str] = set()
    for file in files[:400]:
        try:
            text = file.read_text("utf-8", errors="ignore")[:80_000].lower()
        except OSError:
            continue
        for name, needles in markers.items():
            if any(needle in text for needle in needles):
                found.add(name)
    return sorted(found)


def _package_managers(files: list[Path]) -> list[str]:
    markers = {
        "pyproject.toml": "python/pyproject",
        "requirements.txt": "python/pip",
        "package.json": "node/npm",
        "Cargo.toml": "rust/cargo",
        "go.mod": "go/modules",
        "Gemfile": "ruby/bundler",
        "composer.json": "php/composer",
    }
    return sorted({markers[file.name] for file in files if file.name in markers})


def _entrypoints(root: Path, files: list[Path]) -> list[dict[str, Any]]:
    entrypoints: list[dict[str, Any]] = []
    for file in files:
        if file.suffix == ".py" and file.name in {"cli.py", "main.py", "app.py", "__main__.py"}:
            entrypoints.append(_python_entrypoint(root, file))
        elif file.suffix == ".py":
            parsed = _python_entrypoint(root, file)
            if parsed["arguments"]:
                entrypoints.append(parsed)
    return entrypoints[:20]


def _python_entrypoint(root: Path, file: Path) -> dict[str, Any]:
    arguments = _parse_python_arguments(file)
    return {
        "id": slugify(file.stem),
        "name": file.stem,
        "kind": "python_script",
        "path": _rel(root, file),
        "base_command": ["python3", str(file)],
        "arguments": arguments,
        "safe_to_probe": False,
        "description": f"Python entrypoint `{_rel(root, file)}`",
    }


def _parse_python_arguments(file: Path) -> list[dict[str, Any]]:
    try:
        tree = ast.parse(file.read_text("utf-8", errors="ignore")[:300_000])
    except (OSError, SyntaxError):
        return []
    result: list[dict[str, Any]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr != "add_argument":
            continue
        flags = [_literal(arg) for arg in node.args if isinstance(_literal(arg), str)]
        flags = [flag for flag in flags if isinstance(flag, str)]
        if not flags:
            continue
        option_flags = [flag for flag in flags if flag.startswith("-")]
        name = (option_flags[-1] if option_flags else flags[0]).lstrip("-").replace("-", "_")
        kwargs = {keyword.arg: _literal(keyword.value) for keyword in node.keywords if keyword.arg}
        action = str(kwargs.get("action") or "")
        choices = kwargs.get("choices")
        kind = "boolean" if action in {"store_true", "store_false"} else "text"
        if isinstance(choices, (list, tuple)):
            kind = "choice"
        result.append(
            {
                "name": name,
                "kind": kind,
                "required": bool(kwargs.get("required", False)),
                "flags": option_flags,
                "choices": [str(item) for item in choices] if isinstance(choices, (list, tuple)) else [],
                "default": kwargs.get("default")
                if isinstance(kwargs.get("default"), (str, int, float, bool))
                else None,
                "description": str(kwargs.get("help") or ""),
                "positional": not option_flags,
            }
        )
    return result


def _literal(node: ast.AST) -> Any:
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError):
        return None


def _risks(files: list[Path]) -> list[str]:
    risks: set[str] = set()
    risky = re.compile(r"\b(sudo|rm\s+-rf|subprocess\.run|shell=True|os\.system|eval\(|exec\()\b")
    for file in files[:600]:
        if file.suffix not in {".py", ".js", ".ts", ".sh", ".md"}:
            continue
        try:
            text = file.read_text("utf-8", errors="ignore")[:100_000]
        except OSError:
            continue
        if risky.search(text):
            risks.add(f"Review potentially dangerous behavior in {_rel(file.parent, file)}")
    return sorted(risks)[:20]


def _license_summary(path: Path) -> str:
    root = path if path.is_dir() else path.parent
    for name in ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING", "NOTICE"):
        candidate = root / name
        if candidate.is_file():
            try:
                first = " ".join(candidate.read_text("utf-8", errors="ignore").splitlines()[:4])
            except OSError:
                first = ""
            return f"Found {name}: {first[:300]}"
    return "No top-level license file detected."


def _rel(root: Path, path: Path) -> str:
    try:
        return str(path.relative_to(root if root.is_dir() else root.parent))
    except ValueError:
        return str(path)
