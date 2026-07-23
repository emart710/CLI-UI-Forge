from __future__ import annotations

import hashlib
import os
import re
import shlex
from pathlib import Path
from typing import Any

from cli_ui_forge.determinism import content_hash
from cli_ui_forge.util import ensure_within, slugify

from .online import GitHubMetadataClient, normalize_remote_url, tree_hash, utc_now
from .repository import DiscoveryRepository

SOURCE_TYPES = {
    "REFERENCE_ONLY",
    "DOCUMENTATION",
    "CHEAT_SHEET",
    "PROMPT_LIBRARY",
    "AGENT_SKILL",
    "TOOL_ADAPTER",
    "LOCAL_APPLICATION",
    "EXECUTABLE",
    "TERMINAL_RECIPE",
    "CODE_REFERENCE",
    "TEST_HELPER",
    "PACKAGE_RECIPE",
    "API_DEFINITION",
    "MCP_SERVER",
}

UNSAFE_RECIPE_PATTERNS = [
    re.compile(r"\bsudo\b|\bsu\b"),
    re.compile(r"\|\s*(?:sh|bash|zsh)\b"),
    re.compile(r"\b(?:curl|wget)\b.*\|"),
    re.compile(r"[;&|<>`]"),
    re.compile(r"\$\(|\$\{"),
    re.compile(r"\b(?:rm|dd|mkfs|shred|wipefs)\b"),
    re.compile(r"\b(?:base64|openssl)\b.*\b(?:-d|-decode|enc)\b"),
]


def normalize_source_type(value: str) -> str:
    source_type = value.strip().upper() or "REFERENCE_ONLY"
    if source_type not in SOURCE_TYPES:
        raise ValueError(f"Unsupported skill source type: {source_type}")
    return source_type


def infer_source_type(locator: str) -> str:
    value = locator.strip()
    lower = value.lower()
    if lower.startswith(("http://", "https://")):
        if "github.com" in lower or "gitlab.com" in lower:
            return "AGENT_SKILL"
        if lower.endswith((".json", ".yaml", ".yml")):
            return "API_DEFINITION"
        return "DOCUMENTATION"
    path = Path(os.path.expanduser(value))
    if path.exists():
        if path.is_dir():
            return "CODE_REFERENCE" if (path / ".git").exists() else "LOCAL_APPLICATION"
        if os.access(path, os.X_OK):
            return "EXECUTABLE"
        if path.name in {"SKILL.md", "skill.json"}:
            return "AGENT_SKILL"
        return "DOCUMENTATION"
    return "REFERENCE_ONLY"


def parse_terminal_recipe(command: str) -> dict[str, Any]:
    text = command.strip()
    if not text:
        raise ValueError("Terminal recipe command is required.")
    for pattern in UNSAFE_RECIPE_PATTERNS:
        if pattern.search(text):
            raise ValueError("Unsafe terminal recipe requires elevated review and was not saved for execution.")
    try:
        tokens = shlex.split(text)
    except ValueError as exc:
        raise ValueError(f"Could not parse terminal recipe: {exc}") from exc
    if not tokens:
        raise ValueError("Terminal recipe command is required.")
    executable = tokens[0]
    package_manager = executable if executable in {"pipx", "pip", "npm", "cargo", "brew", "go", "git", "uv"} else ""
    package = _recipe_package(tokens, package_manager)
    network = package_manager in {"pipx", "pip", "npm", "cargo", "brew", "go", "git", "uv"}
    host_modifications = package_manager in {"brew"} or "-g" in tokens or "--global" in tokens
    risk_level = "review" if network or host_modifications else "low"
    return {
        "executable": executable,
        "arguments": tokens[1:],
        "package_manager": package_manager,
        "package": package,
        "version": _recipe_version(package),
        "network_requirements": network,
        "host_modifications": host_modifications,
        "privileges": "user",
        "shell_features": [],
        "risks": _recipe_risks(package_manager, host_modifications, network),
        "risk_level": risk_level,
        "parsed_at": utc_now(),
        "execution_allowed": False,
    }


class SkillSourceManager:
    def __init__(
        self,
        repository: DiscoveryRepository,
        quarantine_dir: Path,
        *,
        github_client: GitHubMetadataClient,
    ) -> None:
        self.repository = repository
        self.quarantine_dir = quarantine_dir.expanduser().resolve()
        self.github_client = github_client

    def add_source(
        self,
        locator: str,
        *,
        source_type: str = "",
        name: str = "",
        description: str = "",
        purpose: str = "",
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        locator = locator.strip()
        if not locator:
            raise ValueError("Source locator is required.")
        normalized_type = normalize_source_type(source_type or infer_source_type(locator))
        display_name = name.strip() or _source_name(locator)
        source = self.repository.add_skill_source(
            {
                "name": display_name,
                "source_type": normalized_type,
                "locator": _normalize_locator(locator),
                "description": description,
                "purpose": purpose,
                "tags": tags or [],
                "state": "added",
                "trust_level": "untrusted",
                "enabled": False,
                "permissions": [],
                "update_policy": "notify_only",
                "provenance": {"added_at": utc_now(), "source": "user"},
            }
        )
        return source

    def inspect_source(self, source_id: str, *, approved_network: bool = False) -> dict[str, Any]:
        source = self.repository.get_skill_source(source_id)
        locator = str(source["locator"])
        source_type = str(source["source_type"])
        findings: list[str] = []
        permissions = [{"permission": "metadata_only", "approved": True}]
        updates: dict[str, Any] = {"state": "inspected", "last_inspected": utc_now()}

        if source_type in {"DOCUMENTATION", "REFERENCE_ONLY", "CHEAT_SHEET", "PROMPT_LIBRARY"}:
            permissions.append({"permission": "retrieval_context", "approved": True})
            updates["trust_level"] = "inspected_reference"
            updates["permissions"] = permissions
            updates["checksum"] = content_hash({"locator": locator, "type": source_type})
            findings.append("Reference-only source cannot execute commands or modify files.")
        elif locator.startswith(("http://", "https://")) and "github.com" in locator.lower():
            if not approved_network:
                findings.append("GitHub metadata lookup was not run because online approval is required.")
                updates["permissions"] = permissions
                updates["notes"] = "Run inspect with online approval to pin a commit."
            else:
                updates.update(self._inspect_github_source(source_id, locator, findings, permissions))
        else:
            updates.update(self._inspect_local_source(locator, findings, permissions))

        reviewed = self.repository.update_skill_source(source_id, updates)
        self.repository.record_source_review(
            source_id,
            {
                "decision": "review",
                "findings": findings,
                "version_id": reviewed.get("pinned_commit", ""),
            },
        )
        return self.repository.get_skill_source(source_id)

    def quarantine_source(self, source_id: str, *, approved_download: bool = False) -> dict[str, Any]:
        source = self.repository.get_skill_source(source_id)
        locator = str(source["locator"])
        version_id = _active_version_id(source)
        if locator.startswith(("http://", "https://")) and "github.com" in locator.lower():
            if not approved_download:
                raise ValueError("Quarantine download requires explicit approval.")
            remote = normalize_remote_url(locator)
            if not remote or not remote.owner or not remote.repo:
                raise ValueError("GitHub source URL could not be normalized.")
            ref = str(source.get("pinned_commit") or "")
            if not ref:
                raise ValueError("GitHub source must be inspected and pinned before quarantine.")
            files = self.github_client.download_tree(remote.owner, remote.repo, ref)
            quarantine_path, checksum = self._write_quarantine(source_id, ref, files)
        else:
            path = Path(os.path.expanduser(locator)).resolve()
            if not path.exists():
                raise ValueError("Local source path does not exist.")
            quarantine_path = self.quarantine_dir / source_id / (str(source.get("checksum") or "local")[:16])
            quarantine_path.mkdir(parents=True, exist_ok=True)
            checksum = _local_source_checksum(path)
        self.repository.record_quarantine(source_id, version_id, str(quarantine_path), checksum)
        self.repository.update_skill_source(
            source_id,
            {"state": "quarantined", "checksum": checksum, "last_updated": utc_now(), "enabled": False},
        )
        return self.repository.get_skill_source(source_id)

    def approve_source(self, source_id: str) -> dict[str, Any]:
        source = self.repository.get_skill_source(source_id)
        if source["state"] not in {"inspected", "quarantined", "reviewed", "update_available"}:
            raise ValueError("Source must be inspected before approval.")
        raw_permissions = source.get("permissions")
        permissions = raw_permissions if isinstance(raw_permissions, list) else []
        approved_permissions = []
        for item in permissions:
            if isinstance(item, dict):
                permission = str(item.get("permission") or "")
                approved_permissions.append({**item, "approved": permission in {"metadata_only", "retrieval_context"}})
        updated = self.repository.update_skill_source(
            source_id,
            {
                "state": "approved",
                "trust_level": "approved_retrieval",
                "permissions": approved_permissions,
                "enabled": False,
                "last_updated": utc_now(),
            },
        )
        self.repository.record_source_review(
            source_id,
            {"decision": "approved_for_retrieval_only", "findings": ["No executable permission was granted."]},
        )
        return updated

    def enable_source(self, source_id: str) -> dict[str, Any]:
        source = self.repository.get_skill_source(source_id)
        if source["state"] != "approved":
            raise ValueError("Only approved sources can be enabled.")
        raw_permissions = source.get("permissions")
        permissions = raw_permissions if isinstance(raw_permissions, list) else []
        executable = any(
            isinstance(item, dict)
            and str(item.get("permission") or "").startswith("run_")
            and bool(item.get("approved"))
            for item in permissions
        )
        if executable:
            raise ValueError("Executable skill permissions require a separate sandbox approval flow.")
        return self.repository.update_skill_source(
            source_id,
            {"state": "enabled", "enabled": True, "trust_level": "enabled_retrieval", "last_updated": utc_now()},
        )

    def disable_source(self, source_id: str) -> dict[str, Any]:
        return self.repository.update_skill_source(
            source_id,
            {"state": "disabled", "enabled": False, "last_updated": utc_now()},
        )

    def update_check(self, source_id: str, *, approved_network: bool = False) -> dict[str, Any]:
        source = self.repository.get_skill_source(source_id)
        locator = str(source["locator"])
        if not (locator.startswith(("http://", "https://")) and "github.com" in locator.lower()):
            update_id = self.repository.record_source_update(
                source_id,
                {"status": "not_applicable", "from_version": source.get("pinned_commit", ""), "changed_files": []},
            )
            return {
                "update_id": update_id,
                "status": "not_applicable",
                "source": self.repository.get_skill_source(source_id),
            }
        if not approved_network:
            raise ValueError("Update checks for GitHub sources require online approval.")
        remote = normalize_remote_url(locator)
        if not remote or not remote.owner or not remote.repo:
            raise ValueError("GitHub source URL could not be normalized.")
        metadata = self.github_client.repository(remote.owner, remote.repo)
        latest = str(metadata.get("latest_commit_sha") or metadata.get("default_branch_commit") or "")
        current = str(source.get("pinned_commit") or "")
        status = "up_to_date" if latest and latest == current else "update_available"
        changed_files = (
            [{"from": current, "to": latest, "source": "official GitHub metadata"}]
            if status == "update_available"
            else []
        )
        update_id = self.repository.record_source_update(
            source_id,
            {"status": status, "from_version": current, "to_version": latest, "changed_files": changed_files},
        )
        if status == "update_available":
            self.repository.update_skill_source(source_id, {"state": "update_available", "last_updated": utc_now()})
        return {
            "update_id": update_id,
            "status": status,
            "changed_files": changed_files,
            "source": self.repository.get_skill_source(source_id),
        }

    def rollback(self, source_id: str) -> dict[str, Any]:
        source = self.repository.get_skill_source(source_id)
        versions = source.get("versions") if isinstance(source.get("versions"), list) else []
        if not versions:
            raise ValueError("No pinned version is available for rollback.")
        self.repository.record_source_update(
            source_id,
            {
                "status": "rollback_available",
                "from_version": source.get("pinned_commit", ""),
                "to_version": versions[0].get("commit_sha", ""),
                "changed_files": [],
            },
        )
        return {"rollback_available": True, "source": self.repository.get_skill_source(source_id)}

    def _inspect_github_source(
        self,
        source_id: str,
        locator: str,
        findings: list[str],
        permissions: list[dict[str, Any]],
    ) -> dict[str, Any]:
        remote = normalize_remote_url(locator)
        if not remote or not remote.owner or not remote.repo:
            raise ValueError("GitHub source URL could not be normalized.")
        metadata = self.github_client.repository(remote.owner, remote.repo)
        commit = str(metadata.get("latest_commit_sha") or metadata.get("default_branch_commit") or "")
        if not commit:
            raise ValueError("GitHub metadata did not include a commit to pin.")
        files = self.github_client.tree_files(remote.owner, remote.repo, commit)
        source_tree_hash = tree_hash(files)
        checksum = content_hash({"commit": commit, "tree": source_tree_hash, "locator": remote.canonical_url})
        executable_files = [
            str(item.get("path") or "")
            for item in files
            if _looks_executable_path(str(item.get("path") or "")) or bool(item.get("executable", False))
        ]
        license_id = str(metadata.get("license") or "unknown")
        version_id = self.repository.record_source_version(
            source_id,
            {
                "commit_sha": commit,
                "tree_hash": source_tree_hash,
                "checksum": checksum,
                "metadata": {"remote": remote.to_dict(), "repository": metadata},
            },
        )
        for item in files[:200]:
            path = str(item.get("path") or "")
            if path:
                self.repository.record_source_file(
                    source_id,
                    version_id,
                    {
                        "path": path,
                        "file_type": Path(path).suffix.lstrip("."),
                        "checksum": str(item.get("sha") or ""),
                        "executable": bool(item.get("executable", False)) or _looks_executable_path(path),
                    },
                )
        permissions.append({"permission": "retrieval_context", "approved": False})
        if executable_files:
            permissions.append({"permission": "run_approved_tool_in_sandbox", "approved": False})
            findings.append(
                f"Executable or script-like files require separate review: {', '.join(executable_files[:5])}"
            )
        findings.append(f"Pinned GitHub source to commit {commit}.")
        findings.append("No scripts were executed during inspection.")
        return {
            "state": "inspected",
            "trust_level": "inspected_untrusted",
            "permissions": permissions,
            "pinned_commit": commit,
            "pinned_version": commit[:12],
            "checksum": checksum,
            "detected_license": license_id,
            "provenance": {"remote": remote.to_dict(), "metadata": metadata, "tree_hash": source_tree_hash},
            "notes": f"Pinned version recorded as {version_id}.",
        }

    def _inspect_local_source(
        self,
        locator: str,
        findings: list[str],
        permissions: list[dict[str, Any]],
    ) -> dict[str, Any]:
        path = Path(os.path.expanduser(locator)).resolve()
        if not path.exists():
            raise ValueError("Local source path does not exist.")
        checksum = _local_source_checksum(path)
        license_id = _local_license(path)
        permissions.append({"permission": "read_selected_source_files", "approved": False})
        if path.is_file() and os.access(path, os.X_OK):
            permissions.append({"permission": "run_approved_tool_in_sandbox", "approved": False})
            findings.append("Executable local source requires separate sandbox approval.")
        findings.append("Local source was inspected as metadata; no code was executed.")
        return {
            "state": "inspected",
            "trust_level": "inspected_untrusted",
            "permissions": permissions,
            "checksum": checksum,
            "detected_license": license_id,
            "pinned_version": checksum[:12],
            "provenance": {"path": str(path), "kind": "local", "inspected_at": utc_now()},
        }

    def _write_quarantine(self, source_id: str, ref: str, files: dict[str, bytes]) -> tuple[Path, str]:
        if not files:
            raise ValueError("No files were available for quarantine download.")
        root = self.quarantine_dir / source_id / slugify(ref[:24] or "pinned")
        root.mkdir(parents=True, exist_ok=True)
        hasher = hashlib.sha256()
        for relative, content in sorted(files.items()):
            if not _safe_relative_path(relative):
                raise ValueError("Archive traversal was detected during quarantine.")
            destination = root / relative
            ensure_within(destination, root)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content)
            hasher.update(relative.encode("utf-8"))
            hasher.update(hashlib.sha256(content).digest())
        return root, hasher.hexdigest()


def _source_name(locator: str) -> str:
    parsed = normalize_remote_url(locator)
    if parsed and parsed.repo:
        return parsed.repo
    return Path(locator.rstrip("/")).name or "Skill source"


def _normalize_locator(locator: str) -> str:
    if locator.startswith(("http://", "https://")):
        return locator.rstrip("/")
    return str(Path(os.path.expanduser(locator)).resolve()) if Path(os.path.expanduser(locator)).exists() else locator


def _recipe_package(tokens: list[str], manager: str) -> str:
    if not manager:
        return ""
    if manager == "git" and len(tokens) >= 3 and tokens[1] == "clone":
        return tokens[2]
    if manager == "go" and len(tokens) >= 3 and tokens[1] == "install":
        return tokens[2]
    if len(tokens) >= 3 and tokens[1] == "install":
        packages = [token for token in tokens[2:] if not token.startswith("-")]
        return packages[0] if packages else ""
    return ""


def _recipe_version(package: str) -> str:
    if "@" in package and not package.startswith("@"):
        return package.rsplit("@", 1)[1]
    if "==" in package:
        return package.rsplit("==", 1)[1]
    return ""


def _recipe_risks(manager: str, host_modifications: bool, network: bool) -> list[str]:
    risks = ["Stored recipe is data only; it is never silently executed."]
    if network:
        risks.append("Network access is required if the user later approves execution.")
    if host_modifications:
        risks.append("Host package installation can modify user-scoped tooling.")
    if manager == "git":
        risks.append("Repository clone content must be inspected before use.")
    return risks


def _safe_relative_path(path: str) -> bool:
    candidate = Path(path)
    return bool(path) and not candidate.is_absolute() and ".." not in candidate.parts


def _looks_executable_path(path: str) -> bool:
    lower = path.lower()
    return lower.endswith((".sh", ".bash", ".zsh", ".py", ".js", ".mjs")) or "/bin/" in lower or "scripts/" in lower


def _local_source_checksum(path: Path) -> str:
    if path.is_file():
        try:
            return hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            return content_hash({"path": str(path), "unreadable": True})
    payload: list[dict[str, int | str]] = []
    for child in path.rglob("*"):
        if len(payload) >= 2000:
            break
        if child.is_file() and not child.is_symlink():
            try:
                payload.append({"path": str(child.relative_to(path)), "size": child.stat().st_size})
            except OSError:
                continue
    return content_hash(payload)


def _local_license(path: Path) -> str:
    root = path if path.is_dir() else path.parent
    for name in ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING", "NOTICE"):
        if (root / name).is_file():
            return name
    return "unknown"


def _active_version_id(source: dict[str, Any]) -> str:
    raw_versions = source.get("versions")
    versions = raw_versions if isinstance(raw_versions, list) else []
    if versions and isinstance(versions[0], dict):
        return str(versions[0].get("version_id") or "")
    commit = str(source.get("pinned_commit") or source.get("checksum") or "")
    return content_hash({"source_id": source.get("source_id"), "version": commit})[:24]
