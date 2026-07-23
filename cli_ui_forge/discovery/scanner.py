from __future__ import annotations

import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cli_ui_forge.determinism import deterministic_id

from .models import CandidateScore, RepositoryRecord, ScanSummary, WorktreeInfo
from .online import normalize_remote_url

DEFAULT_SCAN_ROOTS = (
    "~/Projects",
    "~/Code",
    "~/Developer",
    "~/Development",
    "~/Repos",
    "~/Repositories",
    "~/GitHub",
    "~/Documents/Projects",
    "~/Desktop",
)

DEFAULT_EXCLUDED_NAMES = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "env",
    "target",
    "dist",
    "build",
    "coverage",
    "htmlcov",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "vendor",
    "Pods",
    "DerivedData",
    ".gradle",
    ".tox",
    ".nox",
    ".cache",
    ".Trash",
    "Library",
    ".ssh",
    ".gnupg",
}

PROJECT_MARKERS = {
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "requirements.txt",
    "package.json",
    "Cargo.toml",
    "go.mod",
    "Gemfile",
    "composer.json",
    "Makefile",
    "README.md",
    "cli.py",
    "main.py",
}

LANGUAGE_SUFFIXES = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".rs": "rust",
    ".go": "go",
    ".java": "java",
    ".rb": "ruby",
    ".php": "php",
    ".sh": "shell",
    ".html": "html",
    ".css": "css",
}


@dataclass
class ScanOptions:
    max_depth: int = 4
    max_repositories: int = 200
    max_files_per_repository: int = 5000
    max_bytes_per_repository: int = 50_000_000
    follow_symlinks: bool = False
    include_hidden: bool = False
    excluded_folders: list[str] = field(default_factory=list)


class LocalRepositoryScanner:
    def __init__(self, *, home: Path | None = None, options: ScanOptions | None = None) -> None:
        self.home = (home or Path.home()).expanduser().resolve()
        self.options = options or ScanOptions()

    def default_roots(self) -> list[str]:
        roots: list[str] = []
        for item in DEFAULT_SCAN_ROOTS:
            expanded = Path(os.path.expanduser(item)).resolve()
            if expanded.exists() and self._root_is_allowed(expanded):
                roots.append(str(expanded))
        return roots

    def scan(self, roots: list[str] | None = None) -> ScanSummary:
        started = time.monotonic()
        requested_roots = roots if roots is not None else self.default_roots()
        safe_roots = [self._validate_root(Path(os.path.expanduser(root))) for root in requested_roots]
        scan_id = deterministic_id(
            "scan",
            {
                "roots": [str(root) for root in safe_roots],
                "started_bucket": int(time.time()),
                "options": self.options.__dict__,
            },
        )
        summary = ScanSummary(scan_id=scan_id, status="completed", roots=[str(root) for root in safe_roots])
        by_fingerprint: dict[str, RepositoryRecord] = {}
        skipped_by_fingerprint = 0

        for root in safe_roots:
            for path in self._walk(root, summary):
                summary.current_path = str(path)
                if len(by_fingerprint) >= self.options.max_repositories:
                    summary.repositories_skipped += 1
                    continue
                candidate = self._inspect_candidate(path)
                if not candidate:
                    continue
                if candidate.fingerprint in by_fingerprint:
                    existing = by_fingerprint[candidate.fingerprint]
                    if _prefer_primary(candidate, existing):
                        candidate.worktrees = [*candidate.worktrees, *existing.worktrees]
                        candidate.metadata["local_paths"] = sorted(
                            {
                                *[str(item) for item in existing.metadata.get("local_paths", [])],
                                *[str(item) for item in candidate.metadata.get("local_paths", [])],
                            }
                        )
                        by_fingerprint[candidate.fingerprint] = candidate
                        skipped_by_fingerprint += 1
                        continue
                    existing.worktrees.extend(candidate.worktrees)
                    existing.metadata["local_paths"] = sorted(
                        {
                            *[str(item) for item in existing.metadata.get("local_paths", [])],
                            candidate.primary_path,
                        }
                    )
                    skipped_by_fingerprint += 1
                    continue
                by_fingerprint[candidate.fingerprint] = candidate

        repositories = [item.to_dict() for item in by_fingerprint.values()]
        summary.repositories = repositories
        summary.repositories_found = len(repositories)
        summary.worktrees_detected = sum(len(item.get("worktrees", [])) for item in repositories)
        summary.repositories_deduplicated = skipped_by_fingerprint
        summary.elapsed_seconds = round(time.monotonic() - started, 3)
        return summary

    def _validate_root(self, root: Path) -> Path:
        resolved = root.expanduser().resolve()
        if not resolved.exists():
            raise ValueError(f"Scan root does not exist: {resolved}")
        if not resolved.is_dir():
            raise ValueError(f"Scan root must be a directory: {resolved}")
        if not self._root_is_allowed(resolved):
            raise ValueError(f"Refusing unsafe repository scan root: {resolved}")
        return resolved

    def _root_is_allowed(self, root: Path) -> bool:
        if root == Path("/"):
            return False
        sensitive = [
            self.home / "Library",
            self.home / ".ssh",
            self.home / ".gnupg",
            self.home / ".aws",
            self.home / ".config" / "gh",
        ]
        try:
            return not any(root == item or item in root.parents or root in item.parents for item in sensitive)
        except RuntimeError:
            return False

    def _walk(self, root: Path, summary: ScanSummary) -> list[Path]:
        result: list[Path] = []
        excluded_roots = {Path(os.path.expanduser(item)).resolve() for item in self.options.excluded_folders}

        def visit(path: Path, depth: int) -> None:
            if depth > self.options.max_depth:
                return
            try:
                if any(path == item or item in path.parents for item in excluded_roots):
                    summary.excluded_folders.append(str(path))
                    return
            except RuntimeError:
                summary.excluded_folders.append(str(path))
                return
            if path.name in DEFAULT_EXCLUDED_NAMES:
                summary.excluded_folders.append(str(path))
                return
            if not self.options.include_hidden and path.name.startswith(".") and path != root:
                summary.excluded_folders.append(str(path))
                return
            if path.is_symlink() and not self.options.follow_symlinks:
                summary.excluded_folders.append(str(path))
                return
            summary.folders_scanned += 1
            result.append(path)
            try:
                children = [child for child in path.iterdir() if child.is_dir()]
            except PermissionError:
                summary.permission_errors.append(str(path))
                return
            except OSError as exc:
                summary.permission_errors.append(f"{path}: {exc.__class__.__name__}")
                return
            for child in sorted(children, key=lambda item: item.name):
                visit(child, depth + 1)

        visit(root, 0)
        return result

    def _inspect_candidate(self, path: Path) -> RepositoryRecord | None:
        git_warning = _git_file_warning(path)
        is_git = _looks_like_git_repository(path) and not git_warning
        is_bare = _looks_like_bare_repository(path)
        is_local_project = _looks_like_local_project(path)
        if not (is_git or is_bare or is_local_project or git_warning):
            return None

        git = self._git_metadata(path) if is_git or is_bare else {}
        inventory = self._inventory(path)
        warnings = list(inventory.get("warnings", []))
        if git_warning:
            warnings.append(git_warning)
        inventory["warnings"] = warnings
        remotes = _parse_remotes(git.get("remotes", ""))
        primary_remote = remotes[0] if remotes else {}
        common_dir = str(git.get("common_dir") or "")
        fingerprint = _repository_fingerprint(path, common_dir, primary_remote)
        repo_id = deterministic_id("repo", fingerprint)
        worktree = WorktreeInfo(
            path=str(git.get("toplevel") or path),
            branch=str(git.get("branch") or ""),
            head=str(git.get("head") or ""),
            dirty=bool(git.get("dirty", False)),
            git_common_dir=common_dir,
            warnings=warnings,
        )
        score = _score_candidate(inventory)
        metadata = {
            **inventory,
            "local_paths": [str(git.get("toplevel") or path)],
            "git": {
                "is_git_repository": bool(is_git),
                "is_bare_repository": bool(is_bare),
                "is_local_only": not remotes,
                "current_branch": git.get("branch", ""),
                "current_head": git.get("head", ""),
                "dirty": bool(git.get("dirty", False)),
            },
            "scan_evidence": "bounded filesystem and read-only git inspection; no repository code was executed",
        }
        return RepositoryRecord(
            repo_id=repo_id,
            display_name=path.name,
            fingerprint=fingerprint,
            primary_path=str(git.get("toplevel") or path),
            git_common_dir=common_dir,
            remote_identity=str(primary_remote.get("canonical_url", "")),
            visibility=str(primary_remote.get("visibility", "local_only" if not remotes else "unknown")),
            metadata=metadata,
            candidate_score=score.to_dict(),
            worktrees=[worktree.to_dict()],
            remotes=remotes,
        )

    def _git_metadata(self, path: Path) -> dict[str, Any]:
        is_bare = _run_git(path, ["rev-parse", "--is-bare-repository"]).strip() == "true"
        toplevel = str(path) if is_bare else _run_git(path, ["rev-parse", "--show-toplevel"]).strip()
        common_dir = _run_git(path, ["rev-parse", "--git-common-dir"]).strip()
        head = _run_git(path, ["rev-parse", "HEAD"]).strip()
        branch = _run_git(path, ["branch", "--show-current"]).strip()
        status = _run_git(path, ["status", "--porcelain=v2"]).strip()
        remotes = _run_git(path, ["remote", "-v"])
        return {
            "is_bare": is_bare,
            "toplevel": toplevel or str(path),
            "common_dir": str((path / common_dir).resolve())
            if common_dir and not Path(common_dir).is_absolute()
            else common_dir,
            "head": head,
            "branch": branch,
            "dirty": bool(status),
            "remotes": remotes,
        }

    def _inventory(self, path: Path) -> dict[str, Any]:
        files: list[Path] = []
        generated_dirs: set[str] = set()
        total_size = 0
        warnings: list[str] = []
        root = path
        for child in _bounded_files(root, self.options.max_files_per_repository):
            try:
                stat = child.stat()
            except OSError:
                continue
            total_size += stat.st_size
            if total_size > self.options.max_bytes_per_repository:
                warnings.append("Repository size limit reached; inventory is partial.")
                break
            if any(part in DEFAULT_EXCLUDED_NAMES for part in child.parts):
                generated_dirs.update(part for part in child.parts if part in DEFAULT_EXCLUDED_NAMES)
                continue
            files.append(child)
        languages = _languages(files)
        frameworks = _frameworks(root, files)
        entrypoints = _entrypoints(root, files)
        package_managers = _package_managers(files)
        existing_ui = _existing_ui(root, files)
        docs = _named_files(root, files, {"README.md", "README.rst", "docs.md"})
        licenses = _named_files(root, files, {"LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING", "NOTICE"})
        security = _named_files(root, files, {"SECURITY.md", "SECURITY.txt"})
        ci = [str(_rel(root, item)) for item in files if ".github/workflows" in str(_rel(root, item))]
        return {
            "last_modified_time": _latest_mtime(files),
            "approximate_source_size": total_size,
            "file_count": len(files),
            "languages": languages,
            "frameworks": frameworks,
            "package_managers": package_managers,
            "build_systems": _build_systems(files),
            "entrypoints": entrypoints,
            "cli_frameworks": [item for item in frameworks if item in {"argparse", "click", "typer", "clap"}],
            "api_specifications": _named_suffixes(root, files, {".openapi.json", ".openapi.yaml", ".swagger.json"}),
            "existing_ui": existing_ui,
            "existing_desktop_packaging": _existing_desktop_packaging(root, files),
            "test_frameworks": _test_frameworks(files),
            "documentation_files": docs,
            "license_files": licenses,
            "security_files": security,
            "container_files": _named_files(root, files, {"Dockerfile", "docker-compose.yml", "Containerfile"}),
            "ci_files": ci,
            "generated_build_folders": sorted(generated_dirs),
            "candidate_applications": _candidate_applications(root, files),
            "warnings": warnings,
        }


def _run_git(path: Path, command: list[str], *, timeout: float = 3.0, output_limit: int = 80_000) -> str:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
    }
    args = ["git", "-c", "core.hooksPath=/dev/null", "-c", "credential.helper=", "-C", str(path), *command]
    try:
        completed = subprocess.run(
            args,
            shell=False,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    output = (completed.stdout or "") + (completed.stderr or "")
    if completed.returncode == 0:
        return (completed.stdout or "")[:output_limit]
    return output[:output_limit]


def _looks_like_git_repository(path: Path) -> bool:
    git_entry = path / ".git"
    return git_entry.is_dir() or git_entry.is_file()


def _looks_like_bare_repository(path: Path) -> bool:
    return (path / "HEAD").is_file() and (path / "objects").is_dir() and (path / "refs").is_dir()


def _looks_like_local_project(path: Path) -> bool:
    try:
        names = {item.name for item in path.iterdir()}
    except OSError:
        return False
    return bool(PROJECT_MARKERS & names)


def _git_file_warning(path: Path) -> str:
    git_file = path / ".git"
    if not git_file.is_file():
        return ""
    try:
        text = git_file.read_text("utf-8", errors="replace")[:4096]
    except OSError:
        return "Unreadable .git file; repository was treated as local metadata only."
    if "\x00" in text or "\n" in text.strip().replace("\n", "", 1):
        return "Unexpected .git file content; repository code and git metadata were not executed."
    stripped = text.strip()
    if not stripped.startswith("gitdir:"):
        return "Unexpected .git file content; repository code and git metadata were not executed."
    git_dir = stripped[len("gitdir:") :].strip()
    if not git_dir:
        return "Unexpected .git file content; repository code and git metadata were not executed."
    git_dir_path = Path(git_dir)
    if not git_dir_path.is_absolute():
        git_dir_path = path / git_dir_path
    try:
        if not git_dir_path.is_dir():
            return "Missing .git target; repository was treated as local metadata only."
    except OSError:
        return "Unreadable .git target; repository was treated as local metadata only."
    return ""


def _parse_remotes(raw: str) -> list[dict[str, Any]]:
    remotes: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for line in raw.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        name, url = parts[0], parts[1]
        identity = normalize_remote_url(url)
        if not identity:
            continue
        key = (name, identity.canonical_url or identity.url_redacted)
        if key in seen:
            continue
        seen.add(key)
        payload = identity.to_dict()
        payload["name"] = name
        payload["remote_id"] = deterministic_id("remote", payload)
        remotes.append(payload)
    return remotes


def _repository_fingerprint(path: Path, common_dir: str, primary_remote: dict[str, Any]) -> str:
    remote = primary_remote.get("canonical_url", "")
    common = common_dir or str(path.resolve())
    return deterministic_id("repo_fingerprint", {"common_dir": common, "remote": remote})


def _prefer_primary(candidate: RepositoryRecord, existing: RepositoryRecord) -> bool:
    candidate_path = Path(candidate.primary_path)
    existing_path = Path(existing.primary_path)
    candidate_git_dir = (candidate_path / ".git").is_dir()
    existing_git_dir = (existing_path / ".git").is_dir()
    if candidate_git_dir != existing_git_dir:
        return candidate_git_dir
    return len(str(candidate_path)) < len(str(existing_path))


def _bounded_files(root: Path, max_files: int) -> list[Path]:
    if root.is_file():
        return [root]
    files: list[Path] = []
    for current, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [
            name for name in sorted(dirnames) if name not in DEFAULT_EXCLUDED_NAMES and not name.startswith(".")
        ]
        current_path = Path(current)
        for name in sorted(filenames):
            if len(files) >= max_files:
                return files
            child = current_path / name
            if child.is_symlink() or any(part in DEFAULT_EXCLUDED_NAMES for part in child.parts):
                continue
            files.append(child)
    return files


def _languages(files: list[Path]) -> dict[str, int]:
    result: dict[str, int] = {}
    for file in files:
        language = LANGUAGE_SUFFIXES.get(file.suffix.lower())
        if language:
            result[language] = result.get(language, 0) + 1
    return result


def _frameworks(root: Path, files: list[Path]) -> list[str]:
    found: set[str] = set()
    for file in files[:600]:
        rel = str(_rel(root, file))
        if file.name == "Cargo.toml":
            text = _read_limited(file).lower()
            if "clap" in text:
                found.add("clap")
        if file.name == "package.json":
            text = _read_limited(file).lower()
            if "react" in text:
                found.add("react")
            if "vue" in text:
                found.add("vue")
            if "svelte" in text:
                found.add("svelte")
        if file.suffix == ".py":
            text = _read_limited(file).lower()
            if "import argparse" in text or "from argparse" in text:
                found.add("argparse")
            if "import click" in text or "from click" in text:
                found.add("click")
            if "import typer" in text or "from typer" in text:
                found.add("typer")
            if "fastapi" in text:
                found.add("fastapi")
            if "flask" in text:
                found.add("flask")
        if rel.endswith(".rs"):
            text = _read_limited(file).lower()
            if "clap::" in text or "derive(clap" in text or "derive(parser" in text:
                found.add("clap")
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


def _build_systems(files: list[Path]) -> list[str]:
    markers = {"Makefile": "make", "pyproject.toml": "python-build", "Cargo.toml": "cargo", "package.json": "npm"}
    return sorted({markers[file.name] for file in files if file.name in markers})


def _entrypoints(root: Path, files: list[Path]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for file in files:
        rel = str(_rel(root, file))
        if file.suffix == ".py" and file.name in {"cli.py", "main.py", "__main__.py", "app.py"}:
            result.append({"path": rel, "kind": "python", "command_count": _python_command_count(file)})
        elif file.name == "Cargo.toml":
            result.append({"path": rel, "kind": "rust", "command_count": _rust_command_count(root)})
        elif file.name == "package.json":
            result.append({"path": rel, "kind": "node", "command_count": _package_script_count(file)})
    return result[:40]


def _existing_ui(root: Path, files: list[Path]) -> list[str]:
    result = []
    for file in files:
        rel = str(_rel(root, file))
        if file.name in {"index.html", "vite.config.ts", "vite.config.js", "next.config.js"}:
            result.append(rel)
        elif file.suffix in {".tsx", ".jsx"}:
            result.append(rel)
    return result[:40]


def _existing_desktop_packaging(root: Path, files: list[Path]) -> list[str]:
    names = {"tauri.conf.json", "electron-builder.json", "forge.config.js"}
    return [str(_rel(root, file)) for file in files if file.name in names or "electron" in file.name.lower()][:40]


def _candidate_applications(root: Path, files: list[Path]) -> list[dict[str, Any]]:
    by_parent: dict[Path, list[str]] = {}
    for file in files:
        if file.name in PROJECT_MARKERS:
            by_parent.setdefault(file.parent, []).append(file.name)
    result = []
    for parent, markers in sorted(by_parent.items(), key=lambda item: str(item[0]))[:20]:
        result.append({"path": str(_rel(root, parent)), "markers": sorted(markers)})
    return result


def _named_files(root: Path, files: list[Path], names: set[str]) -> list[str]:
    return [str(_rel(root, file)) for file in files if file.name in names][:40]


def _named_suffixes(root: Path, files: list[Path], suffixes: set[str]) -> list[str]:
    result = []
    for file in files:
        lower = file.name.lower()
        if any(lower.endswith(suffix) for suffix in suffixes):
            result.append(str(_rel(root, file)))
    return result[:40]


def _test_frameworks(files: list[Path]) -> list[str]:
    found: set[str] = set()
    names = {file.name for file in files}
    if "pytest.ini" in names or any(file.name.startswith("test_") and file.suffix == ".py" for file in files):
        found.add("pytest")
    if any(file.name.endswith(".test.ts") or file.name.endswith(".spec.ts") for file in files):
        found.add("javascript-test")
    if any("tests" in file.parts and file.suffix == ".rs" for file in files):
        found.add("cargo-test")
    return sorted(found)


def _score_candidate(metadata: dict[str, Any]) -> CandidateScore:
    dimensions = {
        "cli_detected": 2 if metadata.get("cli_frameworks") else 0,
        "useful_commands": min(3, sum(int(item.get("command_count", 0)) for item in metadata.get("entrypoints", []))),
        "existing_api_detected": 1 if metadata.get("api_specifications") else 0,
        "file_workflows": 1 if metadata.get("documentation_files") or metadata.get("entrypoints") else 0,
        "existing_gui_absent": 2 if not metadata.get("existing_ui") else -1,
        "documentation_quality": 1 if metadata.get("documentation_files") else 0,
        "test_availability": 1 if metadata.get("test_frameworks") else 0,
        "build_reproducibility": 1 if metadata.get("package_managers") else 0,
        "security_risk": -2 if metadata.get("security_files") == [] and metadata.get("warnings") else 0,
        "license_clarity": 1 if metadata.get("license_files") else 0,
        "platform_compatibility": 1,
    }
    score = sum(dimensions.values())
    if score >= 7:
        label = "Strong"
    elif score >= 4:
        label = "Moderate"
    else:
        label = "Needs review"
    why: list[str] = []
    warnings: list[str] = []
    if metadata.get("cli_frameworks"):
        why.append(f"{', '.join(metadata['cli_frameworks'])} CLI framework detected")
    if metadata.get("entrypoints"):
        why.append(f"{len(metadata['entrypoints'])} likely entrypoint(s) found")
    if not metadata.get("existing_ui"):
        why.append("No existing graphical interface detected")
    else:
        warnings.append("Existing UI found; a desktop wrapper may be better than a new UI.")
    if metadata.get("test_frameworks"):
        why.append("Tests are present")
    if not metadata.get("license_files"):
        warnings.append("License file was not detected.")
    warnings.extend(str(item) for item in metadata.get("warnings", []))
    return CandidateScore(label=label, score=score, dimensions=dimensions, why=why, warnings=warnings)


def _python_command_count(file: Path) -> int:
    text = _read_limited(file)
    add_argument = len(re.findall(r"\.add_argument\(", text))
    click_command = len(re.findall(r"@[\w.]*click\.(?:command|group)\(", text))
    typer_command = len(re.findall(r"@app\.command\(", text))
    return max(add_argument, click_command, typer_command, 1)


def _rust_command_count(root: Path) -> int:
    count = 0
    for file in (root / "src").glob("**/*.rs") if (root / "src").exists() else []:
        text = _read_limited(file)
        count += len(re.findall(r"Subcommand|derive\(Parser\)|derive\(Subcommand\)", text))
    return max(count, 1)


def _package_script_count(file: Path) -> int:
    text = _read_limited(file)
    return max(text.count('"scripts"'), 1)


def _read_limited(path: Path, limit: int = 120_000) -> str:
    try:
        return path.read_text("utf-8", errors="ignore")[:limit]
    except OSError:
        return ""


def _latest_mtime(files: list[Path]) -> str:
    latest = 0.0
    for file in files:
        try:
            latest = max(latest, file.stat().st_mtime)
        except OSError:
            continue
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(latest)) if latest else ""


def _rel(root: Path, child: Path) -> Path:
    try:
        return child.relative_to(root)
    except ValueError:
        return child
