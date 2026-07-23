from __future__ import annotations

import os
import re
import shlex
from pathlib import Path
from typing import Any

from cli_ui_forge.determinism import content_hash
from cli_ui_forge.safety import redact_mapping
from cli_ui_forge.util import reject_shell_syntax

from .models import IntakePlan

INSTALL_MANAGERS = {"pipx", "pip", "npm", "cargo", "go", "apt", "brew"}
ARCHIVE_SUFFIXES = {".zip", ".tar", ".tgz", ".gz", ".bz2", ".xz"}
UNSAFE_TOKENS = {"sudo", "su", "curl", "wget"}
UNSAFE_SHELL = re.compile(r"[<>$()]|\\\n|\b(eval|exec|source)\b")


def create_intake_plan(source: str) -> IntakePlan:
    original = source.strip()
    if not original:
        raise ValueError("Import source is required.")
    _reject_unsafe_shell(original)
    parsed_command = _parse_install_command(original)
    if parsed_command:
        normalized = f"{parsed_command['package_manager']} install {parsed_command.get('package', '')}".strip()
        return IntakePlan(
            source_type="install_command",
            original_source=original,
            normalized_source=normalized,
            source_fingerprint=_fingerprint("install_command", normalized, parsed_command),
            trust_status="requires_approval",
            warnings=parsed_command["warnings"],
            approvals_required=parsed_command["approvals_required"],
            parsed_command=parsed_command,
            license_status="package metadata must be reviewed before redistribution",
            detected_secrets_status="redacted",
        )

    source_type = _classify_source(original)
    normalized = _normalize_source(original, source_type)
    warnings: list[str] = []
    approvals = ["approve_import"]
    file_count = 0
    languages: dict[str, int] = {}
    license_status = "unknown"
    commit_sha = ""
    if source_type in {"local_git", "local_folder", "python_script", "node_script", "shell_script", "executable"}:
        path = Path(os.path.expanduser(original)).resolve()
        file_count = _count_files(path)
        languages = _language_summary(path)
        license_status = _license_status(path)
        commit_sha = _git_head(path)
    if source_type == "remote_git":
        approvals.extend(["approve_network", "approve_clone"])
        warnings.append("Remote repository import is parsed only until network clone is explicitly approved.")
    if source_type == "archive":
        warnings.append("Archive extraction requires path traversal and symlink checks before import.")
    if source_type in {"executable", "python_script", "node_script", "shell_script", "installed_command"}:
        warnings.append("Help probing and execution are deferred until sandbox approval.")
    if source_type == "unsupported":
        warnings.append("Source type is not supported by the current Repo-to-App Studio slice.")

    return IntakePlan(
        source_type=source_type,
        original_source=original,
        normalized_source=normalized,
        source_fingerprint=_fingerprint(source_type, normalized, {"commit_sha": commit_sha, "file_count": file_count}),
        trust_status="deterministically_observed" if source_type.startswith("local_") else "requires_approval",
        warnings=warnings,
        approvals_required=approvals,
        parsed_command={},
        license_status=license_status,
        commit_sha=commit_sha,
        imported_file_count=file_count,
        language_summary=languages,
        detected_secrets_status="not_scanned",
    )


def _reject_unsafe_shell(value: str) -> None:
    reject_shell_syntax(value)
    lowered = value.lower()
    if UNSAFE_SHELL.search(value):
        raise ValueError("Shell expansion, redirection, subshells, and inline execution are not accepted.")
    if "curl" in lowered and ("sh" in lowered or "bash" in lowered):
        raise ValueError(
            "curl/wget installer scripts require special review and are not parsed as safe install commands."
        )


def _parse_install_command(value: str) -> dict[str, Any]:
    try:
        tokens = shlex.split(value)
    except ValueError as exc:
        raise ValueError(f"Could not parse import command: {exc}") from exc
    if not tokens:
        return {}
    if tokens[0] in UNSAFE_TOKENS:
        raise ValueError("Privileged or network script bootstrap commands require special review.")
    manager = tokens[0]
    if manager not in INSTALL_MANAGERS:
        return {}
    if len(tokens) < 2:
        raise ValueError("Install command is missing an action and package name.")
    warnings: list[str] = []
    approvals = ["approve_install_plan", "approve_network"]
    package = ""
    version = ""
    flags: list[str] = []
    action = tokens[1]
    if manager in {"pipx", "pip", "cargo", "apt", "brew"}:
        if action != "install":
            raise ValueError(f"Only `{manager} install ...` commands are parsed in this slice.")
        package_tokens = [token for token in tokens[2:] if not token.startswith("-")]
        flags = [token for token in tokens[2:] if token.startswith("-")]
        package = package_tokens[0] if package_tokens else ""
    elif manager == "npm":
        if action != "install":
            raise ValueError("Only `npm install ...` commands are parsed in this slice.")
        payload = tokens[2:]
        flags = [token for token in payload if token.startswith("-")]
        package_tokens = [token for token in payload if not token.startswith("-")]
        package = package_tokens[0] if package_tokens else ""
    elif manager == "go":
        if action != "install":
            raise ValueError("Only `go install ...` commands are parsed in this slice.")
        package = tokens[2] if len(tokens) > 2 else ""
    if not package:
        raise ValueError("Install command is missing a package name.")
    if "@" in package and not package.startswith("@"):
        package, version = package.rsplit("@", 1)
    if manager == "apt":
        approvals.append("approve_host_package_manager")
        warnings.append("apt modifies the host package database and is never executed without explicit approval.")
    if manager == "brew":
        approvals.append("approve_host_package_manager")
        warnings.append("brew modifies the host package database and is never executed without explicit approval.")
    if any(flag in {"--force", "--unsafe-perm", "--global", "-g"} for flag in flags):
        warnings.append("Install flags request broader host changes and require review.")
    return redact_mapping(
        {
            "package_manager": manager,
            "action": action,
            "package": package,
            "version": version,
            "flags": flags,
            "network_required": True,
            "host_modification_risk": manager in {"apt", "brew"} or "-g" in flags or "--global" in flags,
            "expected_install_location": _expected_install_location(manager),
            "approvals_required": approvals,
            "warnings": warnings,
        }
    )


def _classify_source(value: str):
    if value.startswith(("http://", "https://")):
        if value.endswith((".json", ".yaml", ".yml")):
            return "api_url"
        return "remote_git" if value.endswith(".git") or "github.com/" in value or "gitlab.com/" in value else "api_url"
    expanded = Path(os.path.expanduser(value))
    suffixes = {expanded.suffix.lower(), "".join(expanded.suffixes[-2:]).lower()}
    if expanded.exists():
        if expanded.is_dir() and (expanded / ".git").exists():
            return "local_git"
        if expanded.is_dir():
            return "local_folder"
        if expanded.suffix.lower() in ARCHIVE_SUFFIXES or suffixes & ARCHIVE_SUFFIXES:
            return "archive"
        if expanded.suffix == ".py":
            return "python_script"
        if expanded.suffix in {".js", ".mjs", ".cjs", ".ts"}:
            return "node_script"
        if expanded.suffix in {".sh", ".bash", ".zsh"}:
            return "shell_script"
        if expanded.name.lower().startswith("openapi") or expanded.suffix.lower() in {".yaml", ".yml", ".json"}:
            return "openapi_file"
        return "executable" if os.access(expanded, os.X_OK) else "local_folder"
    if re.match(r"^[A-Za-z0-9_.+-]+$", value):
        return "installed_command"
    return "unsupported"


def _normalize_source(value: str, source_type: str) -> str:
    if source_type in {
        "local_git",
        "local_folder",
        "archive",
        "executable",
        "python_script",
        "node_script",
        "shell_script",
        "openapi_file",
    }:
        return str(Path(os.path.expanduser(value)).resolve())
    return value.rstrip("/")


def _fingerprint(source_type: str, normalized: str, extra: dict[str, Any]) -> str:
    return content_hash({"source_type": source_type, "normalized": normalized, "extra": extra})


def _count_files(path: Path) -> int:
    if path.is_file():
        return 1
    count = 0
    for child in path.rglob("*"):
        if child.is_file() and not _ignored(child):
            count += 1
        if count >= 20_000:
            break
    return count


def _language_summary(path: Path) -> dict[str, int]:
    suffix_map = {
        ".py": "python",
        ".js": "javascript",
        ".ts": "typescript",
        ".tsx": "typescript",
        ".rs": "rust",
        ".go": "go",
        ".java": "java",
        ".rb": "ruby",
        ".php": "php",
        ".sh": "shell",
    }
    paths = (
        [path] if path.is_file() else [child for child in path.rglob("*") if child.is_file() and not _ignored(child)]
    )
    result: dict[str, int] = {}
    for child in paths[:5000]:
        language = suffix_map.get(child.suffix.lower())
        if language:
            result[language] = result.get(language, 0) + 1
    return result


def _license_status(path: Path) -> str:
    root = path if path.is_dir() else path.parent
    for name in ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING", "NOTICE"):
        candidate = root / name
        if candidate.is_file():
            return f"found:{name}"
    return "not_detected"


def _git_head(path: Path) -> str:
    root = path if path.is_dir() else path.parent
    head = root / ".git" / "HEAD"
    if not head.is_file():
        return ""
    try:
        text = head.read_text("utf-8").strip()
    except OSError:
        return ""
    if text.startswith("ref:"):
        ref = root / ".git" / text.split(" ", 1)[1]
        try:
            return ref.read_text("utf-8").strip()
        except OSError:
            return ""
    return text


def _ignored(path: Path) -> bool:
    return any(part in {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build"} for part in path.parts)


def _expected_install_location(manager: str) -> str:
    return {
        "pipx": "isolated pipx environment",
        "pip": "active Python environment",
        "npm": "project or global npm prefix",
        "cargo": "Cargo bin directory",
        "go": "GOBIN or GOPATH/bin",
        "apt": "system package database",
        "brew": "Homebrew prefix",
    }.get(manager, "unknown")
