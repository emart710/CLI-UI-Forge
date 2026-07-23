from __future__ import annotations

import base64
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from typing import Any, Protocol

from cli_ui_forge.determinism import content_hash, stable_json
from cli_ui_forge.safety import redact_sensitive

from .models import RemoteIdentity


class GitHubMetadataClient(Protocol):
    def repository(self, owner: str, repo: str) -> dict[str, Any]: ...

    def languages(self, owner: str, repo: str) -> dict[str, int]: ...

    def readme(self, owner: str, repo: str) -> dict[str, Any]: ...

    def latest_release(self, owner: str, repo: str) -> dict[str, Any]: ...

    def contributors(self, owner: str, repo: str) -> list[dict[str, Any]]: ...

    def search_similar(self, query: str, *, limit: int = 5) -> list[dict[str, Any]]: ...

    def tree_files(self, owner: str, repo: str, ref: str) -> list[dict[str, Any]]: ...

    def download_tree(self, owner: str, repo: str, ref: str) -> dict[str, bytes]: ...


class OfflineGitHubClient:
    def repository(self, owner: str, repo: str) -> dict[str, Any]:
        raise RuntimeError("GitHub lookup requires explicit online approval and network access.")

    def languages(self, owner: str, repo: str) -> dict[str, int]:
        return {}

    def readme(self, owner: str, repo: str) -> dict[str, Any]:
        return {}

    def latest_release(self, owner: str, repo: str) -> dict[str, Any]:
        return {}

    def contributors(self, owner: str, repo: str) -> list[dict[str, Any]]:
        return []

    def search_similar(self, query: str, *, limit: int = 5) -> list[dict[str, Any]]:
        return []

    def tree_files(self, owner: str, repo: str, ref: str) -> list[dict[str, Any]]:
        return []

    def download_tree(self, owner: str, repo: str, ref: str) -> dict[str, bytes]:
        return {}


class GitHubApiClient:
    def __init__(self, *, token: str | None = None, timeout: float = 10.0) -> None:
        self.token = token or os.environ.get("GITHUB_TOKEN") or ""
        self.timeout = timeout

    def repository(self, owner: str, repo: str) -> dict[str, Any]:
        payload = self._get_json(f"https://api.github.com/repos/{owner}/{repo}")
        if not isinstance(payload, dict):
            return {}
        default_branch = str(payload.get("default_branch") or "")
        latest_commit = ""
        if default_branch:
            branch = self._get_json(f"https://api.github.com/repos/{owner}/{repo}/branches/{default_branch}")
            if isinstance(branch, dict):
                raw_commit = branch.get("commit")
                commit = raw_commit if isinstance(raw_commit, dict) else {}
                latest_commit = str(commit.get("sha") or "")
        return {
            "source": f"https://api.github.com/repos/{owner}/{repo}",
            "retrieved_at": utc_now(),
            "description": payload.get("description") or "",
            "homepage": payload.get("homepage") or "",
            "topics": payload.get("topics") if isinstance(payload.get("topics"), list) else [],
            "default_branch": default_branch,
            "latest_commit_sha": latest_commit,
            "license": (payload.get("license") or {}).get("spdx_id")
            if isinstance(payload.get("license"), dict)
            else "",
            "stars": int(payload.get("stargazers_count") or 0),
            "forks": int(payload.get("forks_count") or 0),
            "open_issues": int(payload.get("open_issues_count") or 0),
            "archived": bool(payload.get("archived")),
            "fork": bool(payload.get("fork")),
            "private": bool(payload.get("private")),
            "html_url": payload.get("html_url") or "",
        }

    def languages(self, owner: str, repo: str) -> dict[str, int]:
        payload = self._get_json(f"https://api.github.com/repos/{owner}/{repo}/languages")
        return {str(key): int(value) for key, value in payload.items()} if isinstance(payload, dict) else {}

    def readme(self, owner: str, repo: str) -> dict[str, Any]:
        payload = self._get_json(f"https://api.github.com/repos/{owner}/{repo}/readme")
        if not isinstance(payload, dict):
            return {}
        content = str(payload.get("content") or "")
        decoded = ""
        if content:
            try:
                decoded = base64.b64decode(content).decode("utf-8", errors="ignore")
            except ValueError:
                decoded = ""
        return {
            "source": f"https://api.github.com/repos/{owner}/{repo}/readme",
            "retrieved_at": utc_now(),
            "path": payload.get("path") or "README",
            "sha": payload.get("sha") or "",
            "summary": decoded[:2000],
            "content_hash": content_hash(decoded[:100_000]),
        }

    def latest_release(self, owner: str, repo: str) -> dict[str, Any]:
        try:
            payload = self._get_json(f"https://api.github.com/repos/{owner}/{repo}/releases/latest")
        except RuntimeError:
            return {}
        if not isinstance(payload, dict):
            return {}
        return {
            "source": f"https://api.github.com/repos/{owner}/{repo}/releases/latest",
            "retrieved_at": utc_now(),
            "tag_name": payload.get("tag_name") or "",
            "name": payload.get("name") or "",
            "published_at": payload.get("published_at") or "",
            "body_hash": content_hash(str(payload.get("body") or "")[:100_000]),
        }

    def contributors(self, owner: str, repo: str) -> list[dict[str, Any]]:
        payload = self._get_json(f"https://api.github.com/repos/{owner}/{repo}/contributors?per_page=10")
        if not isinstance(payload, list):
            return []
        result = []
        for item in payload[:10]:
            if isinstance(item, dict):
                result.append(
                    {
                        "login": item.get("login") or "",
                        "contributions": int(item.get("contributions") or 0),
                        "source": f"https://api.github.com/repos/{owner}/{repo}/contributors",
                    }
                )
        return result

    def search_similar(self, query: str, *, limit: int = 5) -> list[dict[str, Any]]:
        params = urllib.parse.urlencode(
            {"q": query, "sort": "stars", "order": "desc", "per_page": max(1, min(limit, 10))}
        )
        payload = self._get_json(f"https://api.github.com/search/repositories?{params}")
        items = payload.get("items", []) if isinstance(payload, dict) else []
        result = []
        for item in items[:limit]:
            if isinstance(item, dict):
                result.append(
                    {
                        "full_name": item.get("full_name") or "",
                        "html_url": item.get("html_url") or "",
                        "description": item.get("description") or "",
                        "language": item.get("language") or "",
                        "stars": int(item.get("stargazers_count") or 0),
                        "source": "GitHub repository search",
                        "retrieved_at": utc_now(),
                    }
                )
        return result

    def tree_files(self, owner: str, repo: str, ref: str) -> list[dict[str, Any]]:
        payload = self._get_json(f"https://api.github.com/repos/{owner}/{repo}/git/trees/{ref}?recursive=1")
        tree = payload.get("tree", []) if isinstance(payload, dict) else []
        result = []
        for item in tree[:1000]:
            if isinstance(item, dict) and item.get("type") == "blob":
                result.append(
                    {
                        "path": item.get("path") or "",
                        "sha": item.get("sha") or "",
                        "size": int(item.get("size") or 0),
                        "executable": False,
                    }
                )
        return result

    def download_tree(self, owner: str, repo: str, ref: str) -> dict[str, bytes]:
        raise RuntimeError("Archive download is not implemented for the built-in GitHub client yet.")

    def _get_json(self, url: str) -> Any:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "CLI-UI-Forge",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read(1_000_000).decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            message = f"GitHub returned HTTP {exc.code} for {redact_sensitive(url)}."
            raise RuntimeError(message) from exc
        except OSError as exc:
            raise RuntimeError(f"GitHub lookup failed: {exc}") from exc
        return json.loads(raw)


def normalize_remote_url(raw_url: str) -> RemoteIdentity | None:
    value = raw_url.strip()
    if not value:
        return None
    scp = re.match(r"^(?:[^@]+@)?([^:]+):([^/]+)/(.+?)(?:\.git)?$", value)
    if scp and "://" not in value:
        host, owner, repo = scp.groups()
        return _identity(value, host, owner, repo)
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme in {"http", "https", "ssh", "git"} and parsed.netloc:
        host = parsed.hostname or parsed.netloc
        parts = [part for part in parsed.path.split("/") if part]
        if len(parts) >= 2:
            repo = parts[1]
            if repo.endswith(".git"):
                repo = repo[:-4]
            return _identity(value, host, parts[0], repo)
    return RemoteIdentity(
        raw_url=value,
        url_redacted=redact_remote_url(value),
        host="unknown",
        visibility="unknown",
    )


def redact_remote_url(raw_url: str) -> str:
    value = raw_url.strip()
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme and parsed.netloc:
        netloc = parsed.hostname or parsed.netloc
        path = parsed.path
        return urllib.parse.urlunparse((parsed.scheme, netloc, path, "", "", ""))
    return re.sub(r"(?<=//)[^/@]+@", "", value)


def build_repository_packet(
    *,
    repository_id: str,
    local_evidence: dict[str, Any],
    remote_evidence: dict[str, Any] | None = None,
    similar_projects: list[dict[str, Any]] | None = None,
    existing_ui_forks: list[dict[str, Any]] | None = None,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    remote = remote_evidence or {}
    license_payload = {
        "local": local_evidence.get("license_files", []),
        "remote": remote.get("license", ""),
        "source": remote.get("source", "local evidence"),
    }
    return {
        "schema_version": "1.0",
        "repository_id": repository_id,
        "local_evidence": local_evidence,
        "remote_evidence": remote,
        "similar_projects": similar_projects or [],
        "existing_ui_forks": existing_ui_forks or [],
        "license": license_payload,
        "dependencies": {
            "package_managers": local_evidence.get("package_managers", []),
            "source": "local repository evidence",
        },
        "security": {
            "security_files": local_evidence.get("security_files", []),
            "warnings": warnings or [],
            "source": "local repository evidence and approved remote metadata",
        },
        "recommended_patterns": _recommended_patterns(local_evidence, similar_projects or []),
        "warnings": warnings or [],
        "retrieved_at": utc_now(),
    }


def fetch_github_research(
    remote: RemoteIdentity,
    *,
    client: GitHubMetadataClient,
    local_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if remote.host.lower() != "github.com" or not remote.owner or not remote.repo:
        raise ValueError("GitHub lookup requires a recognized github.com remote.")
    repo_payload = client.repository(remote.owner, remote.repo)
    languages = client.languages(remote.owner, remote.repo)
    readme = client.readme(remote.owner, remote.repo)
    release = client.latest_release(remote.owner, remote.repo)
    contributors = client.contributors(remote.owner, remote.repo)
    raw_topics = repo_payload.get("topics")
    topics = raw_topics if isinstance(raw_topics, list) else []
    query_parts = [remote.repo, *[str(item) for item in topics[:5]]]
    local_metadata = local_metadata or {}
    raw_frameworks = local_metadata.get("frameworks")
    frameworks = raw_frameworks if isinstance(raw_frameworks, list) else []
    query_parts.extend(str(item) for item in frameworks[:3])
    similar = client.search_similar(" ".join(part for part in query_parts if part), limit=5)
    remote_evidence = {
        **repo_payload,
        "canonical_url": remote.canonical_url,
        "languages": languages,
        "readme": readme,
        "latest_release": release,
        "contributors": contributors,
        "claims_source": "official GitHub API metadata",
        "retrieved_at": utc_now(),
    }
    return {
        "remote_evidence": remote_evidence,
        "similar_projects": similar,
        "existing_ui_forks": _candidate_ui_forks(similar),
    }


def tree_hash(files: list[dict[str, Any]]) -> str:
    normalized = [
        {
            "path": str(item.get("path") or ""),
            "sha": str(item.get("sha") or ""),
            "size": int(item.get("size") or 0),
            "executable": bool(item.get("executable", False)),
        }
        for item in files
    ]
    return content_hash(normalized)


def utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _identity(raw_url: str, host: str, owner: str, repo: str) -> RemoteIdentity:
    host = host.lower()
    repo = repo[:-4] if repo.endswith(".git") else repo
    canonical = f"https://{host}/{owner}/{repo}" if owner and repo else ""
    visibility = "public_unknown" if host in {"github.com", "gitlab.com"} else "unknown"
    return RemoteIdentity(
        raw_url=raw_url,
        url_redacted=canonical or redact_remote_url(raw_url),
        host=host,
        owner=owner,
        repo=repo,
        canonical_url=canonical,
        visibility=visibility,
    )


def _candidate_ui_forks(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    needles = ("gui", "ui", "desktop", "electron", "tauri", "web")
    return [item for item in items if any(needle in stable_json(item).lower() for needle in needles)][:5]


def _recommended_patterns(local_evidence: dict[str, Any], similar: list[dict[str, Any]]) -> list[str]:
    patterns: list[str] = []
    if local_evidence.get("existing_ui"):
        patterns.append("Desktop wrapper around existing web UI")
    elif local_evidence.get("cli_frameworks"):
        patterns.append("Command workflow dashboard with command preview and run approval")
    else:
        patterns.append("Read-only project overview before command mapping")
    if similar:
        patterns.append("Compare layouts and testing approaches from similar repositories")
    return patterns
