from __future__ import annotations

import argparse
import json
import platform
import sys
from pathlib import Path
from typing import Any

from .brain.evaluation import EvaluationService
from .brain.export import export_to_path, import_from_path
from .brain.promotion import PromotionService
from .brain.reflection import ReflectionService
from .brain.skills import SkillRegistry, default_skills_root, validate_skill
from .discovery import DiscoveryService
from .platforms import current_platform_report
from .server import REPO_ROOT, _data_dir, main as server_main
from .storage import Storage
from .studio import RepoToAppStudio


def main(argv: list[str] | None = None) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    command_names = {"brain", "skills", "import", "apps", "doctor", "repos", "sources", "recipes"}
    if not argv:
        server_main()
        return
    if argv[0] not in command_names and argv[0] not in {"-h", "--help"}:
        server_main()
        return
    parser = _parser()
    args = parser.parse_args(argv)
    storage = Storage(_data_dir() / "state.sqlite3")
    brain = storage.brain()
    if args.namespace == "brain":
        result = _brain_command(args, brain)
    elif args.namespace == "skills":
        registry = SkillRegistry(default_skills_root(REPO_ROOT / "skills"), brain)
        registry.register_builtins()
        result = _skills_command(args, registry)
    elif args.namespace == "doctor":
        registry = SkillRegistry(default_skills_root(REPO_ROOT / "skills"), brain)
        registry.register_builtins()
        studio = RepoToAppStudio(storage.path, _data_dir(), brain)
        result = _doctor_command(storage, brain, registry, studio)
    elif args.namespace in {"import", "apps"}:
        studio = RepoToAppStudio(storage.path, _data_dir(), brain)
        result = _studio_command(args, studio)
    else:
        discovery = DiscoveryService(storage.path, _data_dir(), brain)
        result = _discovery_command(args, discovery)
    _emit(result, as_json=bool(getattr(args, "json", False)))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="CLI UI Forge")
    sub = parser.add_subparsers(dest="namespace", required=True)

    brain = sub.add_parser("brain", help="Inspect and operate the second brain")
    brain_sub = brain.add_subparsers(dest="command", required=True)
    _add_json(brain_sub.add_parser("status", help="Show second-brain status"))
    search = _add_json(brain_sub.add_parser("search", help="Search memory"))
    search.add_argument("query")
    episodes = _add_json(brain_sub.add_parser("episodes", help="List episodes"))
    episodes.add_argument("--project-id", default="")
    _add_json(brain_sub.add_parser("candidates", help="List improvement candidates"))
    evaluate = _add_json(brain_sub.add_parser("evaluate", help="Evaluate a candidate"))
    evaluate.add_argument("candidate_id")
    approve = _add_json(brain_sub.add_parser("approve", help="Approve and promote a candidate"))
    approve.add_argument("candidate_id")
    reject = _add_json(brain_sub.add_parser("reject", help="Reject a candidate"))
    reject.add_argument("candidate_id")
    _add_json(brain_sub.add_parser("snapshot", help="Create a memory snapshot"))
    export = _add_json(brain_sub.add_parser("export", help="Export memory to JSON"))
    export.add_argument("path")
    import_cmd = _add_json(brain_sub.add_parser("import", help="Import memory from JSON"))
    import_cmd.add_argument("path")
    reflect = _add_json(brain_sub.add_parser("reflect", help="Extract deterministic lesson candidates"))
    reflect.add_argument("--project-id", default="cli-ui-forge")

    skills = sub.add_parser("skills", help="Inspect and operate Agent Skills")
    skills_sub = skills.add_subparsers(dest="command", required=True)
    _add_json(skills_sub.add_parser("list", help="List skills"))
    show = _add_json(skills_sub.add_parser("show", help="Show a skill"))
    show.add_argument("skill_id")
    validate = _add_json(skills_sub.add_parser("validate", help="Validate a skill directory"))
    validate.add_argument("path")
    enable = _add_json(skills_sub.add_parser("enable", help="Enable a skill"))
    enable.add_argument("skill_id")
    disable = _add_json(skills_sub.add_parser("disable", help="Disable a skill"))
    disable.add_argument("skill_id")
    test = _add_json(skills_sub.add_parser("test", help="Validate a skill without executing scripts"))
    test.add_argument("skill_id")

    import_app = _add_json(sub.add_parser("import", help="Import a source into Repo-to-App Studio"))
    import_app.add_argument("source", nargs=argparse.REMAINDER)

    apps = sub.add_parser("apps", help="Inspect imported Repo-to-App Studio apps")
    apps_sub = apps.add_subparsers(dest="command", required=True)
    _add_json(apps_sub.add_parser("list", help="List imported apps"))
    show = _add_json(apps_sub.add_parser("show", help="Show an imported app"))
    show.add_argument("project_id")

    repos = sub.add_parser("repos", help="Discover and inspect local repositories")
    repos_sub = repos.add_subparsers(dest="command", required=True)
    scan = _add_json(repos_sub.add_parser("scan", help="Scan approved repository roots"))
    scan.add_argument("roots", nargs="*")
    scan.add_argument("--defaults", action="store_true", help="Use common project folders")
    scan.add_argument("--max-depth", type=int, default=4)
    scan.add_argument("--max-repositories", type=int, default=200)
    list_repos = _add_json(repos_sub.add_parser("list", help="List discovered repositories"))
    list_repos.add_argument("--include-ignored", action="store_true")
    list_repos.add_argument("--view", default="")
    show_repo = _add_json(repos_sub.add_parser("show", help="Show a discovered repository"))
    show_repo.add_argument("repo_id")
    analyze_repo = _add_json(repos_sub.add_parser("analyze", help="Analyze one selected repository locally"))
    analyze_repo.add_argument("repo_id")
    analyze_repo.add_argument("--worktree-id", default="")
    research_repo = _add_json(repos_sub.add_parser("research", help="Research one repository online after approval"))
    research_repo.add_argument("repo_id")
    research_repo.add_argument("--approve-online", action="store_true")
    ignore_repo = _add_json(repos_sub.add_parser("ignore", help="Never suggest a repository"))
    ignore_repo.add_argument("repo_id")
    ignore_repo.add_argument("--reason", default="user")
    unignore_repo = _add_json(repos_sub.add_parser("unignore", help="Allow suggesting a repository again"))
    unignore_repo.add_argument("repo_id")
    roots = repos_sub.add_parser("roots", help="Manage repository scan roots")
    roots_sub = roots.add_subparsers(dest="roots_command", required=True)
    _add_json(roots_sub.add_parser("list", help="List configured roots"))
    add_root = _add_json(roots_sub.add_parser("add", help="Add a scan root"))
    add_root.add_argument("path")
    remove_root = _add_json(roots_sub.add_parser("remove", help="Remove a scan root"))
    remove_root.add_argument("path")

    sources = sub.add_parser("sources", help="Manage user skill and documentation sources")
    sources_sub = sources.add_subparsers(dest="command", required=True)
    _add_json(sources_sub.add_parser("list", help="List skill sources"))
    add_source = _add_json(sources_sub.add_parser("add", help="Add a source without executing it"))
    add_source.add_argument("locator")
    add_source.add_argument("--type", default="")
    add_source.add_argument("--name", default="")
    add_source.add_argument("--description", default="")
    add_source.add_argument("--purpose", default="")
    show_source = _add_json(sources_sub.add_parser("show", help="Show source details"))
    show_source.add_argument("source_id")
    inspect_source = _add_json(sources_sub.add_parser("inspect", help="Inspect source metadata"))
    inspect_source.add_argument("source_id")
    inspect_source.add_argument("--approve-online", action="store_true")
    quarantine_source = _add_json(sources_sub.add_parser("quarantine", help="Quarantine approved source files"))
    quarantine_source.add_argument("source_id")
    quarantine_source.add_argument("--approve-download", action="store_true")
    approve_source = _add_json(sources_sub.add_parser("approve", help="Approve source for retrieval only"))
    approve_source.add_argument("source_id")
    enable_source = _add_json(sources_sub.add_parser("enable", help="Enable approved retrieval source"))
    enable_source.add_argument("source_id")
    disable_source = _add_json(sources_sub.add_parser("disable", help="Disable a source"))
    disable_source.add_argument("source_id")
    update_source = _add_json(sources_sub.add_parser("update-check", help="Check for source updates"))
    update_source.add_argument("source_id")
    update_source.add_argument("--approve-online", action="store_true")
    rollback_source = _add_json(sources_sub.add_parser("rollback", help="Show rollback availability"))
    rollback_source.add_argument("source_id")

    recipes = sub.add_parser("recipes", help="Save terminal recipes as data")
    recipes_sub = recipes.add_subparsers(dest="command", required=True)
    add_recipe = _add_json(recipes_sub.add_parser("add", help="Add a terminal recipe without running it"))
    add_recipe.add_argument("command_text")
    _add_json(recipes_sub.add_parser("list", help="List terminal recipes"))
    inspect_recipe = _add_json(recipes_sub.add_parser("inspect", help="Inspect a terminal recipe"))
    inspect_recipe.add_argument("recipe_id")

    _add_json(sub.add_parser("doctor", help="Run local installation and data-store diagnostics"))
    return parser


def _add_json(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    parser.add_argument("--json", action="store_true")
    return parser


def _brain_command(args: argparse.Namespace, brain) -> dict[str, Any]:
    if args.command == "status":
        return brain.status().to_dict()
    if args.command == "search":
        return {"results": [item.to_dict() for item in brain.search(args.query)]}
    if args.command == "episodes":
        return {"episodes": brain.list_episodes(args.project_id or None)}
    if args.command == "candidates":
        return {"candidates": brain.list_candidates()}
    if args.command == "evaluate":
        return {"evaluation": EvaluationService(brain).evaluate(args.candidate_id).to_dict()}
    if args.command == "approve":
        print(f"About to promote candidate {args.candidate_id} into active semantic memory after evaluation review.")
        return {"fact_id": PromotionService(brain).approve(args.candidate_id)}
    if args.command == "reject":
        print(f"About to mark candidate {args.candidate_id} as rejected. It remains traceable but excluded.")
        PromotionService(brain).reject(args.candidate_id)
        return {"ok": True}
    if args.command == "snapshot":
        return {"snapshot_id": brain.create_snapshot("cli")}
    if args.command == "export":
        path = export_to_path(brain, Path(args.path))
        return {"path": str(path)}
    if args.command == "import":
        print(f"About to import memory from {args.path}. A snapshot will be created before import.")
        import_from_path(brain, Path(args.path))
        return {"ok": True}
    if args.command == "reflect":
        return {"candidates": [candidate.to_dict() for candidate in ReflectionService(brain).reflect(args.project_id)]}
    raise SystemExit("Unsupported brain command.")


def _skills_command(args: argparse.Namespace, registry: SkillRegistry) -> dict[str, Any]:
    if args.command == "list":
        return {"skills": [skill.to_dict() for skill in registry.list_skills()]}
    if args.command == "show":
        return {"skill": registry.load_skill(args.skill_id).to_dict()}
    if args.command == "validate":
        return {"skill": validate_skill(Path(args.path)).to_dict()}
    if args.command == "enable":
        print(f"About to enable skill {args.skill_id}. Skill files are not executed by enabling.")
        registry.enable(args.skill_id)
        return {"ok": True}
    if args.command == "disable":
        print(f"About to disable skill {args.skill_id}. Existing evidence remains traceable.")
        registry.disable(args.skill_id)
        return {"ok": True}
    if args.command == "test":
        return {"skill": registry.load_skill(args.skill_id).to_dict(), "passed": True, "executed_scripts": False}
    raise SystemExit("Unsupported skills command.")


def _studio_command(args: argparse.Namespace, studio: RepoToAppStudio) -> dict[str, Any]:
    if args.namespace == "import":
        source = " ".join(args.source).strip()
        return {"project": studio.import_source(source)}
    if args.namespace == "apps":
        if args.command == "list":
            return {"projects": studio.list_projects()}
        if args.command == "show":
            return {"project": studio.get_project(args.project_id)}
    raise SystemExit("Unsupported studio command.")


def _discovery_command(args: argparse.Namespace, discovery: DiscoveryService) -> dict[str, Any]:
    if args.namespace == "repos":
        return _repos_command(args, discovery)
    if args.namespace == "sources":
        return _sources_command(args, discovery)
    if args.namespace == "recipes":
        return _recipes_command(args, discovery)
    raise SystemExit("Unsupported discovery command.")


def _repos_command(args: argparse.Namespace, discovery: DiscoveryService) -> dict[str, Any]:
    if args.command == "scan":
        roots = [str(Path(item).expanduser()) for item in getattr(args, "roots", [])]
        return {
            "scan": discovery.scan(
                roots or None,
                use_defaults=bool(args.defaults),
                max_depth=int(args.max_depth),
                max_repositories=int(args.max_repositories),
            )
        }
    if args.command == "list":
        return {
            "repositories": discovery.list_repositories(
                include_ignored=bool(args.include_ignored),
                view=str(args.view or ""),
            )
        }
    if args.command == "show":
        return {"repository": discovery.get_repository(args.repo_id)}
    if args.command == "analyze":
        return {"intelligence": discovery.analyze_repository(args.repo_id, worktree_id=str(args.worktree_id or ""))}
    if args.command == "research":
        return {"intelligence": discovery.research_repository(args.repo_id, approved_online=bool(args.approve_online))}
    if args.command == "ignore":
        return discovery.ignore_repository(args.repo_id, reason=str(args.reason or "user"))
    if args.command == "unignore":
        return discovery.unignore_repository(args.repo_id)
    if args.command == "roots":
        if args.roots_command == "list":
            return {"roots": discovery.list_scan_roots(include_disabled=True)}
        if args.roots_command == "add":
            return {"root": discovery.add_scan_root(args.path)}
        if args.roots_command == "remove":
            return discovery.remove_scan_root(args.path)
    raise SystemExit("Unsupported repos command.")


def _sources_command(args: argparse.Namespace, discovery: DiscoveryService) -> dict[str, Any]:
    if args.command == "list":
        return {"sources": discovery.list_skill_sources()}
    if args.command == "add":
        return {
            "source": discovery.add_skill_source(
                args.locator,
                source_type=str(args.type or ""),
                name=str(args.name or ""),
                description=str(args.description or ""),
                purpose=str(args.purpose or ""),
            )
        }
    if args.command == "show":
        return {"source": discovery.get_skill_source(args.source_id)}
    if args.command == "inspect":
        return {"source": discovery.inspect_skill_source(args.source_id, approved_network=bool(args.approve_online))}
    if args.command == "quarantine":
        return {
            "source": discovery.quarantine_skill_source(args.source_id, approved_download=bool(args.approve_download))
        }
    if args.command == "approve":
        return {"source": discovery.approve_skill_source(args.source_id)}
    if args.command == "enable":
        return {"source": discovery.enable_skill_source(args.source_id)}
    if args.command == "disable":
        return {"source": discovery.disable_skill_source(args.source_id)}
    if args.command == "update-check":
        return {
            "update": discovery.update_check_skill_source(args.source_id, approved_network=bool(args.approve_online))
        }
    if args.command == "rollback":
        return {"rollback": discovery.rollback_skill_source(args.source_id)}
    raise SystemExit("Unsupported sources command.")


def _recipes_command(args: argparse.Namespace, discovery: DiscoveryService) -> dict[str, Any]:
    if args.command == "add":
        return {"recipe": discovery.add_terminal_recipe(args.command_text)}
    if args.command == "list":
        return {"recipes": discovery.list_terminal_recipes()}
    if args.command == "inspect":
        return {"recipe": discovery.get_terminal_recipe(args.recipe_id)}
    raise SystemExit("Unsupported recipes command.")


def _doctor_command(storage: Storage, brain, registry: SkillRegistry, studio: RepoToAppStudio) -> dict[str, Any]:
    brain_status = brain.status()
    skills = registry.list_skills()
    invalid_skills = registry.invalid_skills()
    return {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "data_dir": str(_data_dir()),
        "database": str(storage.path),
        "platform_capabilities": current_platform_report(_data_dir()),
        "brain_schema_version": brain_status.schema_version,
        "brain_database_integrity": brain_status.database_integrity,
        "brain_fts5_available": brain_status.fts5_available,
        "brain_pending_migrations": brain_status.pending_migrations,
        "skills": len(skills),
        "invalid_skills": len(invalid_skills),
        "studio_schema_version": studio.status()["schema_version"],
        "studio_projects": studio.status()["projects"],
        "ok": brain_status.database_integrity == "ok" and not invalid_skills,
    }


def _emit(payload: dict[str, Any], *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True))
        return
    if "results" in payload:
        for item in payload["results"]:
            print(f"{item['item_type']} {item['item_id']}: {item['title']}")
    elif "skills" in payload:
        for item in payload["skills"]:
            print(f"{item['skill_id']} {item['version']} {item['status']} {item['license']}")
    elif "episodes" in payload:
        for item in payload["episodes"]:
            print(f"{item['episode_id']} {item['application_id']} {item['outcome']}")
    elif "candidates" in payload:
        for item in payload["candidates"]:
            print(f"{item['candidate_id']} {item['status']} {item['title']}")
    elif "projects" in payload:
        for item in payload["projects"]:
            print(f"{item['project_id']} {item['status']} {item['name']}")
    elif "repositories" in payload:
        for item in payload["repositories"]:
            score = item.get("candidate_score", {}) if isinstance(item.get("candidate_score"), dict) else {}
            print(
                f"{item['repo_id']} {score.get('label', 'Needs review')} {item['display_name']} {item['primary_path']}"
            )
    elif "roots" in payload:
        for item in payload["roots"]:
            print(f"{item['root_id']} {'enabled' if item['enabled'] else 'disabled'} {item['path']}")
    elif "sources" in payload:
        for item in payload["sources"]:
            enabled = "enabled" if item.get("enabled") else "disabled"
            print(f"{item['source_id']} {item['source_type']} {item['state']} {enabled} {item['name']}")
    elif "recipes" in payload:
        for item in payload["recipes"]:
            print(f"{item['recipe_id']} {item['risk_level']} {item['command_text']}")
    elif "scan" in payload:
        scan = payload["scan"]
        print(f"scan_id: {scan['scan_id']}")
        print(f"repositories_found: {scan['repositories_found']}")
        print(f"worktrees_detected: {scan['worktrees_detected']}")
        print(f"repositories_deduplicated: {scan['repositories_deduplicated']}")
    elif "repository" in payload:
        repo = payload["repository"]
        print(f"repo_id: {repo['repo_id']}")
        print(f"name: {repo['display_name']}")
        print(f"path: {repo['primary_path']}")
        print(f"remote: {repo.get('remote_identity', '') or 'local-only'}")
    elif "source" in payload:
        source = payload["source"]
        print(f"source_id: {source['source_id']}")
        print(f"name: {source['name']}")
        print(f"state: {source['state']}")
        print(f"enabled: {source['enabled']}")
    elif "recipe" in payload:
        recipe = payload["recipe"]
        print(f"recipe_id: {recipe['recipe_id']}")
        print(f"risk_level: {recipe['risk_level']}")
        print(f"execution_allowed: {recipe['parsed'].get('execution_allowed', False)}")
    elif "intelligence" in payload:
        packet = payload["intelligence"]
        print(f"repository_id: {packet['repository_id']}")
        print(f"warnings: {len(packet.get('warnings', []))}")
        print(f"blueprints: {len(packet.get('local_evidence', {}).get('blueprints', []))}")
    elif "update" in payload:
        print(f"status: {payload['update']['status']}")
    elif "rollback" in payload:
        print(f"rollback_available: {payload['rollback']['rollback_available']}")
    elif "project" in payload:
        project = payload["project"]
        print(f"project_id: {project['project_id']}")
        print(f"name: {project['name']}")
        print(f"status: {project['status']}")
        print(f"generated_source_dir: {project['generated_source_dir']}")
    else:
        for key, value in payload.items():
            print(f"{key}: {value}")
