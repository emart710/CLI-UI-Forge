from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from cli_ui_forge.determinism import deterministic_id
from cli_ui_forge.studio.blueprints import generate_blueprints
from cli_ui_forge.studio.intake import create_intake_plan
from cli_ui_forge.studio.schema import validate_capability_schema
from cli_ui_forge.studio.xray import analyze_intake

from .online import (
    GitHubApiClient,
    GitHubMetadataClient,
    OfflineGitHubClient,
    build_repository_packet,
    fetch_github_research,
    normalize_remote_url,
)
from .repository import DiscoveryRepository
from .scanner import DEFAULT_SCAN_ROOTS, LocalRepositoryScanner, ScanOptions
from .sources import SkillSourceManager, parse_terminal_recipe


class DiscoveryMemorySink(Protocol):
    def append_event(self, *args: Any, **kwargs: Any) -> Any: ...

    def upsert_episode(self, *args: Any, **kwargs: Any) -> Any: ...


class DiscoveryService:
    def __init__(
        self,
        db_path: str | Path,
        data_dir: str | Path,
        brain: DiscoveryMemorySink | None = None,
        *,
        github_client: GitHubMetadataClient | None = None,
        allow_network: bool = False,
    ) -> None:
        self.repository = DiscoveryRepository(db_path)
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.brain = brain
        self.github_client = github_client or (GitHubApiClient() if allow_network else OfflineGitHubClient())
        self.source_manager = SkillSourceManager(
            self.repository,
            self.data_dir / "source_quarantine",
            github_client=self.github_client,
        )

    def status(self) -> dict[str, Any]:
        return {
            **self.repository.status(),
            "default_roots": self.default_roots(),
            "scan_boundaries": {
                "follow_symlinks": False,
                "include_hidden": False,
                "scan_network_shares": False,
                "scan_removable_drives": False,
                "executes_repository_code": False,
            },
        }

    def default_roots(self) -> list[str]:
        scanner = LocalRepositoryScanner()
        roots = scanner.default_roots()
        return roots if roots else [str(Path(item).expanduser()) for item in DEFAULT_SCAN_ROOTS]

    def list_scan_roots(self, *, include_disabled: bool = False) -> list[dict[str, Any]]:
        return self.repository.list_scan_roots(include_disabled)

    def add_scan_root(self, path: str) -> dict[str, Any]:
        scanner = LocalRepositoryScanner()
        normalized = str(scanner._validate_root(Path(path).expanduser()))  # noqa: SLF001
        return self.repository.add_scan_root(normalized)

    def remove_scan_root(self, root: str) -> dict[str, Any]:
        return {"removed": self.repository.remove_scan_root(root)}

    def scan(
        self,
        roots: list[str] | None = None,
        *,
        use_defaults: bool = False,
        max_depth: int = 4,
        max_repositories: int = 200,
    ) -> dict[str, Any]:
        stored_roots = [item["path"] for item in self.repository.list_scan_roots()]
        requested_roots = roots or (self.default_roots() if use_defaults or not stored_roots else stored_roots)
        before = {
            item["repo_id"]: item["fingerprint"] for item in self.repository.list_repositories(include_ignored=True)
        }
        scanner = LocalRepositoryScanner(options=ScanOptions(max_depth=max_depth, max_repositories=max_repositories))
        summary = scanner.scan(requested_roots)
        ignored_count = 0
        for repo in summary.repositories:
            self.repository.upsert_repository(repo)
            if repo.get("status") == "ignored":
                ignored_count += 1
        summary.ignored_repositories = ignored_count
        payload = summary.to_dict()
        payload["unchanged_repositories"] = sum(
            1 for item in payload["repositories"] if before.get(item["repo_id"]) == item["fingerprint"]
        )
        payload["incremental_scan_behavior"] = (
            "Stable repository fingerprints are reused so unchanged repositories update last-seen metadata "
            "without duplicating cards."
        )
        self.repository.record_scan_run(payload)
        self._record_event(
            "repository_scan_completed",
            {
                "scan_id": summary.scan_id,
                "roots": summary.roots,
                "repositories_found": summary.repositories_found,
                "worktrees_detected": summary.worktrees_detected,
            },
        )
        return payload

    def cancel_scan(self) -> dict[str, Any]:
        return {"ok": True, "cancelled": False, "reason": "No asynchronous scan is active in this vertical slice."}

    def list_repositories(self, *, include_ignored: bool = False, view: str = "") -> list[dict[str, Any]]:
        return self.repository.list_repositories(include_ignored=include_ignored, view=view)

    def get_repository(self, repo_id: str) -> dict[str, Any]:
        return self.repository.get_repository(repo_id)

    def ignore_repository(self, repo_id: str, reason: str = "user") -> dict[str, Any]:
        self.repository.ignore_repository(repo_id, reason)
        self._record_event("repository_ignored", {"repo_id": repo_id, "reason": reason})
        return {"ok": True, "repo_id": repo_id}

    def unignore_repository(self, repo_id: str) -> dict[str, Any]:
        self.repository.unignore_repository(repo_id)
        self._record_event("repository_unignored", {"repo_id": repo_id})
        return {"ok": True, "repo_id": repo_id}

    def analyze_repository(self, repo_id: str, *, worktree_id: str = "") -> dict[str, Any]:
        repo = self.repository.get_repository(repo_id)
        worktree = _selected_worktree(repo, worktree_id)
        source_path = str(worktree.get("path") or repo.get("primary_path") or "")
        if not source_path:
            raise ValueError("Repository has no local worktree to analyze.")
        plan = create_intake_plan(source_path)
        project_id = deterministic_id(
            "discovery_analysis",
            {"repo_id": repo_id, "worktree": source_path, "head": worktree.get("head", "")},
        )
        xray, schema = analyze_intake(plan, project_id)
        schema = validate_capability_schema(schema)
        blueprints = generate_blueprints(schema, xray)
        raw_metadata = repo.get("metadata")
        metadata = raw_metadata if isinstance(raw_metadata, dict) else {}
        local_evidence = {
            **metadata,
            "selected_worktree": worktree,
            "intake": plan.to_dict(),
            "xray": xray.to_dict(),
            "capability_schema": schema.to_dict(),
            "blueprints": [item.to_dict() for item in blueprints],
            "evidence_classes": [
                "Local repository evidence",
                "AI-generated suggestion",
            ],
        }
        packet = build_repository_packet(repository_id=repo_id, local_evidence=local_evidence)
        self.repository.upsert_intelligence(repo_id, packet)
        self._record_event(
            "repository_analyzed",
            {
                "repo_id": repo_id,
                "worktree": source_path,
                "blueprints": len(blueprints),
                "executes_repository_code": False,
            },
        )
        if self.brain:
            self.brain.upsert_episode(
                "repository-discovery",
                repo_id,
                str(repo.get("fingerprint") or repo_id),
                framework=", ".join(xray.frameworks) or "unknown",
                language=", ".join(xray.languages) or "unknown",
                analysis_schema=packet,
                outcome="success",
                confirmation_status="analyzed",
                summary=f"Repository discovery analyzed {repo.get('display_name', repo_id)}",
            )
        return packet

    def research_repository(
        self, repo_id: str, *, approved_online: bool = False, force_refresh: bool = False
    ) -> dict[str, Any]:
        repo = self.repository.get_repository(repo_id)
        raw_local_evidence = repo.get("metadata")
        local_evidence = raw_local_evidence if isinstance(raw_local_evidence, dict) else {}
        raw_remotes = repo.get("remotes")
        remotes = raw_remotes if isinstance(raw_remotes, list) else []
        remote_payload = remotes[0] if remotes and isinstance(remotes[0], dict) else {}
        remote = normalize_remote_url(
            str(remote_payload.get("canonical_url") or remote_payload.get("url_redacted") or "")
        )
        warnings: list[str] = []
        research: dict[str, Any] = {"remote_evidence": {}, "similar_projects": [], "existing_ui_forks": []}
        if not remote or not remote.owner or not remote.repo:
            warnings.append("No public remote was available for online repository intelligence.")
        elif not approved_online:
            warnings.append("Online lookup requires explicit approval; no local source was uploaded.")
        else:
            cached = self.repository.latest_intelligence(repo_id)
            cached_remote = cached.get("remote_evidence") if isinstance(cached.get("remote_evidence"), dict) else {}
            if cached_remote and not force_refresh:
                research = {
                    "remote_evidence": {**cached_remote, "cache_status": "hit"},
                    "similar_projects": cached.get("similar_projects")
                    if isinstance(cached.get("similar_projects"), list)
                    else [],
                    "existing_ui_forks": cached.get("existing_ui_forks")
                    if isinstance(cached.get("existing_ui_forks"), list)
                    else [],
                }
            else:
                try:
                    research = fetch_github_research(remote, client=self.github_client, local_metadata=local_evidence)
                    research["remote_evidence"]["cache_status"] = "miss"
                except Exception as exc:
                    warnings.append(f"Online lookup unavailable: {exc}")
        packet = build_repository_packet(
            repository_id=repo_id,
            local_evidence=local_evidence,
            remote_evidence=research.get("remote_evidence", {}),
            similar_projects=research.get("similar_projects", []),
            existing_ui_forks=research.get("existing_ui_forks", []),
            warnings=warnings,
        )
        self.repository.upsert_intelligence(repo_id, packet)
        self.repository.record_research_result(repo_id, packet)
        self._record_event(
            "repository_researched",
            {"repo_id": repo_id, "approved_online": approved_online, "warnings": warnings},
        )
        return packet

    def add_skill_source(self, locator: str, **kwargs: Any) -> dict[str, Any]:
        source = self.source_manager.add_source(locator, **kwargs)
        self._record_event(
            "skill_source_added", {"source_id": source["source_id"], "source_type": source["source_type"]}
        )
        return source

    def list_skill_sources(self) -> list[dict[str, Any]]:
        return self.repository.list_skill_sources()

    def get_skill_source(self, source_id: str) -> dict[str, Any]:
        return self.repository.get_skill_source(source_id)

    def inspect_skill_source(self, source_id: str, *, approved_network: bool = False) -> dict[str, Any]:
        source = self.source_manager.inspect_source(source_id, approved_network=approved_network)
        self._record_event("skill_source_inspected", {"source_id": source_id, "approved_network": approved_network})
        return source

    def quarantine_skill_source(self, source_id: str, *, approved_download: bool = False) -> dict[str, Any]:
        source = self.source_manager.quarantine_source(source_id, approved_download=approved_download)
        self._record_event("skill_source_quarantined", {"source_id": source_id})
        return source

    def approve_skill_source(self, source_id: str) -> dict[str, Any]:
        source = self.source_manager.approve_source(source_id)
        self._record_event("skill_source_approved", {"source_id": source_id, "permission": "retrieval_only"})
        return source

    def enable_skill_source(self, source_id: str) -> dict[str, Any]:
        source = self.source_manager.enable_source(source_id)
        self._record_event("skill_source_enabled", {"source_id": source_id, "executes_scripts": False})
        return source

    def disable_skill_source(self, source_id: str) -> dict[str, Any]:
        source = self.source_manager.disable_source(source_id)
        self._record_event("skill_source_disabled", {"source_id": source_id})
        return source

    def delete_skill_source(self, source_id: str) -> dict[str, Any]:
        self.repository.delete_skill_source(source_id)
        self._record_event("skill_source_deleted", {"source_id": source_id})
        return {"ok": True}

    def update_check_skill_source(self, source_id: str, *, approved_network: bool = False) -> dict[str, Any]:
        result = self.source_manager.update_check(source_id, approved_network=approved_network)
        self._record_event(
            "skill_source_update_checked",
            {"source_id": source_id, "approved_network": approved_network, "status": result.get("status", "")},
        )
        return result

    def rollback_skill_source(self, source_id: str) -> dict[str, Any]:
        result = self.source_manager.rollback(source_id)
        self._record_event("skill_source_rollback_available", {"source_id": source_id})
        return result

    def record_source_usage(self, source_id: str, project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        source = self.repository.get_skill_source(source_id)
        if not source.get("enabled"):
            raise ValueError("Disabled sources cannot be used as retrieval context.")
        event_id = self.repository.record_usage_event(source_id, project_id, payload)
        self._record_event("skill_source_used", {"source_id": source_id, "project_id": project_id})
        return {"event_id": event_id}

    def record_source_outcome(
        self,
        source_id: str,
        project_id: str,
        outcome: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        outcome_id = self.repository.record_outcome(source_id, project_id, outcome, payload)
        self._record_event(
            "skill_source_outcome_recorded",
            {"source_id": source_id, "project_id": project_id, "outcome": outcome},
        )
        return {"outcome_id": outcome_id}

    def add_terminal_recipe(self, command: str) -> dict[str, Any]:
        parsed = parse_terminal_recipe(command)
        recipe = self.repository.add_terminal_recipe(
            command,
            parsed,
            state="added",
            risk_level=str(parsed.get("risk_level") or "review"),
        )
        self._record_event("terminal_recipe_added", {"recipe_id": recipe["recipe_id"], "execution_allowed": False})
        return recipe

    def list_terminal_recipes(self) -> list[dict[str, Any]]:
        return self.repository.list_terminal_recipes()

    def get_terminal_recipe(self, recipe_id: str) -> dict[str, Any]:
        return self.repository.get_terminal_recipe(recipe_id)

    def _record_event(self, event_type: str, payload: dict[str, Any]) -> None:
        if not self.brain:
            return
        self.brain.append_event(
            event_type,
            payload,
            project_id="repository-discovery",
            application_id="cli-ui-forge",
            trust_level="deterministically_observed",
            provenance={"source": "discovery.service"},
        )


def _selected_worktree(repo: dict[str, Any], worktree_id: str = "") -> dict[str, Any]:
    raw_worktrees = repo.get("worktrees")
    worktrees = raw_worktrees if isinstance(raw_worktrees, list) else []
    if worktree_id:
        for item in worktrees:
            if isinstance(item, dict) and str(item.get("worktree_id")) == worktree_id:
                return item
        raise ValueError("Requested worktree was not found.")
    if worktrees and isinstance(worktrees[0], dict):
        return worktrees[0]
    return {"path": repo.get("primary_path", "")}
