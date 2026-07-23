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
from .server import REPO_ROOT, _data_dir, main as server_main
from .storage import Storage
from .studio import RepoToAppStudio


def main(argv: list[str] | None = None) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    command_names = {"brain", "skills", "import", "apps", "doctor"}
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
    else:
        studio = RepoToAppStudio(storage.path, _data_dir(), brain)
        result = _studio_command(args, studio)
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


def _doctor_command(storage: Storage, brain, registry: SkillRegistry, studio: RepoToAppStudio) -> dict[str, Any]:
    brain_status = brain.status()
    skills = registry.list_skills()
    invalid_skills = registry.invalid_skills()
    return {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "data_dir": str(_data_dir()),
        "database": str(storage.path),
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
    elif "project" in payload:
        project = payload["project"]
        print(f"project_id: {project['project_id']}")
        print(f"name: {project['name']}")
        print(f"status: {project['status']}")
        print(f"generated_source_dir: {project['generated_source_dir']}")
    else:
        for key, value in payload.items():
            print(f"{key}: {value}")
