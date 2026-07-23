from __future__ import annotations

import os
import re
import shlex
import signal
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cli_ui_forge.safety import redact_sensitive
from cli_ui_forge.util import ensure_within

from .schema import validate_capability_schema_payload

UNSAFE_ARGUMENT = re.compile(r"[\x00\r\n`]|&&|\|\||[;|<>$]")
DEFAULT_OUTPUT_LIMIT = 12_000
MAX_OUTPUT_LIMIT = 200_000
MAX_TIMEOUT_SECONDS = 60


@dataclass
class AdapterResult:
    command: list[str]
    exit_code: int | None
    stdout: str
    stderr: str
    changed_files: list[str]
    executed: bool
    timed_out: bool = False
    cancelled: bool = False
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": self.command,
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "changed_files": self.changed_files,
            "executed": self.executed,
            "timed_out": self.timed_out,
            "cancelled": self.cancelled,
            "stdout_truncated": self.stdout_truncated,
            "stderr_truncated": self.stderr_truncated,
            "error": self.error,
        }


def build_command(
    schema: dict[str, Any],
    command_id: str,
    values: dict[str, Any],
    *,
    allowed_roots: list[Path] | None = None,
) -> list[str]:
    validated = validate_capability_schema_payload(schema)
    command_schema = _find_command(validated.to_dict(), command_id)
    command = _base_command(command_schema)
    for argument in command_schema.get("arguments", []):
        if not isinstance(argument, dict):
            continue
        name = str(argument.get("name") or "")
        raw_value = values.get(name)
        kind = str(argument.get("kind") or "text")
        flags = [str(item) for item in argument.get("flags", []) if isinstance(item, str)]
        if kind == "boolean":
            enabled = _bool_value(raw_value)
            if enabled and flags:
                command.append(_safe_token(flags[0], "flag"))
            continue
        if raw_value in (None, ""):
            if argument.get("required"):
                raise ValueError(f"{name} is required.")
            continue
        if kind == "raw_args":
            command.extend(_raw_args(str(raw_value)))
            continue
        value = _coerce_value(argument, raw_value, allowed_roots or [])
        if argument.get("positional"):
            command.append(value)
        elif flags:
            command.extend([_safe_token(flags[0], "flag"), value])
    return command


def run_command(
    schema: dict[str, Any],
    command_id: str,
    values: dict[str, Any],
    *,
    allow_execute: bool = False,
    timeout: int = 10,
    output_limit: int = DEFAULT_OUTPUT_LIMIT,
    working_directory: str | Path | None = None,
    allowed_roots: list[Path] | None = None,
) -> AdapterResult:
    roots = [root.expanduser().resolve() for root in (allowed_roots or [])]
    command = build_command(schema, command_id, values, allowed_roots=roots)
    if not allow_execute:
        return AdapterResult(command=command, exit_code=None, stdout="", stderr="", changed_files=[], executed=False)
    timeout = max(1, min(int(timeout), MAX_TIMEOUT_SECONDS))
    output_limit = max(1, min(int(output_limit), MAX_OUTPUT_LIMIT))
    with tempfile.TemporaryDirectory(prefix="cli-ui-forge-studio-home-") as temp_home:
        cwd = _working_directory(working_directory, roots, Path(temp_home))
        before = _files(cwd)
        env = {"HOME": temp_home, "PATH": os.environ.get("PATH", ""), "TERM": "dumb", "PYTHONUNBUFFERED": "1"}
        try:
            proc = _popen(command, cwd, env)
        except FileNotFoundError as exc:
            return AdapterResult(
                command=command,
                exit_code=127,
                stdout="",
                stderr=redact_sensitive(str(exc)),
                changed_files=[],
                executed=True,
                error=str(exc),
            )
        timed_out = False
        cancelled = False
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            cancelled = _cancel_process_tree(proc)
            stdout, stderr = proc.communicate(timeout=3)
        after = _files(cwd)
    trimmed_stdout, stdout_truncated = _trim_output(stdout or "", output_limit)
    trimmed_stderr, stderr_truncated = _trim_output(stderr or "", output_limit)
    return AdapterResult(
        command=command,
        exit_code=proc.returncode,
        stdout=redact_sensitive(trimmed_stdout),
        stderr=redact_sensitive(trimmed_stderr),
        changed_files=sorted(after - before),
        executed=True,
        timed_out=timed_out,
        cancelled=cancelled,
        stdout_truncated=stdout_truncated,
        stderr_truncated=stderr_truncated,
        error="Command timed out and was cancelled." if timed_out else "",
    )


def _find_command(schema: dict[str, Any], command_id: str) -> dict[str, Any]:
    for command in schema.get("commands", []):
        if isinstance(command, dict) and command.get("id") == command_id:
            return command
    raise ValueError("Unknown command id.")


def _base_command(command_schema: dict[str, Any]) -> list[str]:
    command = command_schema.get("base_command", [])
    if not isinstance(command, list) or not command:
        raise ValueError("Command does not have an executable binding yet.")
    return [_safe_token(str(item), "base command") for item in command if isinstance(item, str)]


def _coerce_value(argument: dict[str, Any], raw_value: Any, allowed_roots: list[Path]) -> str:
    name = str(argument.get("name") or "argument")
    kind = str(argument.get("kind") or "text")
    if kind == "integer":
        return str(int(str(raw_value)))
    if kind == "float":
        return str(float(str(raw_value)))
    value = str(raw_value)
    if kind == "choice":
        choices = [str(item) for item in argument.get("choices", []) if isinstance(item, str)]
        if value not in choices:
            raise ValueError(f"{name} must be one of: {', '.join(choices)}")
    if kind in {"path", "file", "directory"}:
        return _path_value(value, kind, allowed_roots)
    return _safe_token(value, name)


def _path_value(value: str, kind: str, allowed_roots: list[Path]) -> str:
    path = Path(value).expanduser().resolve()
    if allowed_roots and not any(_is_within(path, root) for root in allowed_roots):
        raise ValueError("Path argument is outside the approved working roots.")
    if kind == "file" and not path.is_file():
        raise ValueError("File argument does not exist.")
    if kind == "directory" and not path.is_dir():
        raise ValueError("Directory argument does not exist.")
    return str(path)


def _safe_token(value: str, label: str) -> str:
    if not value:
        raise ValueError(f"{label} cannot be empty.")
    if UNSAFE_ARGUMENT.search(value):
        raise ValueError(f"{label} contains shell control syntax.")
    return value


def _raw_args(value: str) -> list[str]:
    try:
        tokens = shlex.split(value)
    except ValueError as exc:
        raise ValueError(f"Could not parse raw arguments: {exc}") from exc
    return [_safe_token(token, "raw argument") for token in tokens]


def _bool_value(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").lower() in {"1", "true", "yes", "on"}


def _working_directory(working_directory: str | Path | None, allowed_roots: list[Path], temp_home: Path) -> Path:
    if working_directory is None:
        cwd = temp_home / "work"
        cwd.mkdir(parents=True, exist_ok=True)
        return cwd
    cwd = Path(working_directory).expanduser().resolve()
    if not cwd.is_dir():
        raise ValueError("Working directory does not exist.")
    if allowed_roots:
        for root in allowed_roots:
            if _is_within(cwd, root):
                return cwd
        raise ValueError("Working directory is outside the approved roots.")
    return cwd


def _popen(command: list[str], cwd: Path, env: dict[str, str]) -> subprocess.Popen[str]:
    kwargs: dict[str, Any] = {}
    if os.name == "posix":
        kwargs["preexec_fn"] = os.setsid
    elif os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    return subprocess.Popen(
        command,
        cwd=str(cwd),
        env=env,
        shell=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        **kwargs,
    )


def _cancel_process_tree(proc: subprocess.Popen[str]) -> bool:
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGTERM)
        else:
            proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            if os.name == "posix":
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
            proc.wait(timeout=2)
        return True
    except (OSError, ProcessLookupError, subprocess.TimeoutExpired):
        return False


def _trim_output(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit] + "\n[output truncated]", True


def _files(root: Path) -> set[str]:
    if not root.exists():
        return set()
    return {
        str(path.relative_to(root)) for path in root.rglob("*") if path.is_file() and not _ignored_runtime_cache(path)
    }


def _ignored_runtime_cache(path: Path) -> bool:
    parts = set(path.parts)
    return bool(parts & {"__pycache__", ".cache", "Caches"}) or path.suffix in {".pyc", ".pyo"}


def _is_within(child: Path, parent: Path) -> bool:
    try:
        ensure_within(child, parent)
    except ValueError:
        return False
    return True
