from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from cli_ui_forge.determinism import deterministic_id
from cli_ui_forge.util import slugify

from .blueprints import generate_blueprints
from .builder import generate_source_bundle
from .intake import create_intake_plan
from .repository import StudioRepository
from .schema import validate_capability_schema
from .xray import analyze_intake


class StudioMemorySink(Protocol):
    def upsert_episode(self, *args: Any, **kwargs: Any) -> Any: ...

    def append_event(self, *args: Any, **kwargs: Any) -> Any: ...


class RepoToAppStudio:
    def __init__(self, db_path: str | Path, data_dir: str | Path, brain: StudioMemorySink | None = None) -> None:
        self.repository = StudioRepository(db_path)
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.brain = brain

    def import_source(self, source: str) -> dict[str, object]:
        plan = create_intake_plan(source)
        project_id = deterministic_id("studio", plan.source_fingerprint)
        xray, schema = analyze_intake(plan, project_id)
        schema = validate_capability_schema(schema)
        blueprints = generate_blueprints(schema, xray)
        selected = blueprints[0]
        source_dir, build_report = generate_source_bundle(
            self.data_dir / "studio_projects",
            project_id,
            plan,
            xray,
            schema,
            selected,
        )
        project = self.repository.upsert_project(
            project_id=project_id,
            name=_project_name(source, plan.normalized_source),
            intake=plan.to_dict(),
            xray=xray.to_dict(),
            capability_schema=schema.to_dict(),
            blueprints=[item.to_dict() for item in blueprints],
            selected_blueprint_id=selected.blueprint_id,
            generated_source_dir=str(source_dir),
            build_report=build_report.to_dict(),
            status="runnable_exported",
        )
        self.repository.record_audit(project_id, "source_imported", {"source_type": plan.source_type})
        self.repository.record_audit(project_id, "source_analyzed", {"commands": len(schema.commands)})
        self.repository.record_audit(
            project_id, "capability_schema_validated", {"schema_version": schema.schema_version}
        )
        self.repository.record_audit(project_id, "blueprints_created", {"count": len(blueprints)})
        self.repository.record_audit(project_id, "runnable_app_generated", {"generated_source_dir": str(source_dir)})
        self.repository.record_audit(
            project_id,
            "safe_command_executed",
            {
                "passed": any(
                    item.get("name") == "safe_command_execution" and item.get("passed") for item in build_report.tests
                )
            },
        )
        if self.brain:
            self.brain.upsert_episode(
                "repo-to-app-studio",
                project.project_id,
                plan.source_fingerprint,
                framework=", ".join(xray.frameworks) or "unknown",
                language=", ".join(xray.languages) or "unknown",
                analysis_schema={
                    "intake": plan.to_dict(),
                    "xray": xray.to_dict(),
                    "capability_schema": schema.to_dict(),
                    "blueprints": [item.to_dict() for item in blueprints],
                },
                generator_config={
                    "selected_blueprint_id": selected.blueprint_id,
                    "generated_source_dir": str(source_dir),
                },
                outcome="success",
                confirmation_status="runnable_exported",
                summary=f"Repo-to-App Studio imported {project.name}",
            )
            self.brain.append_event(
                "studio_source_imported",
                {"project_id": project.project_id, "source_type": plan.source_type, "name": project.name},
                project_id="repo-to-app-studio",
                application_id=project.project_id,
                trust_level="deterministically_observed",
                provenance={"source": "studio.import_source"},
            )
        return project.to_dict()

    def list_projects(self) -> list[dict[str, object]]:
        return self.repository.list_projects()

    def get_project(self, project_id: str) -> dict[str, object]:
        project = self.repository.get_project(project_id)
        payload = project.to_dict()
        payload["audit"] = self.repository.list_audit(project_id)
        return payload

    def status(self) -> dict[str, object]:
        return self.repository.status()


def _project_name(original: str, normalized: str) -> str:
    source = Path(normalized).name if normalized.startswith("/") else original.rstrip("/").split("/")[-1]
    return slugify(source or "imported-app").replace("-", " ").title()
