from __future__ import annotations

from typing import Any

from cli_ui_forge.models import Analysis

from .provenance import content_hash
from .repository import BrainRepository


def episode_from_analysis(
    repository: BrainRepository,
    analysis: Analysis,
    *,
    project_id: str = "cli-ui-forge",
    outcome: str = "pending",
    confirmation_status: str = "unconfirmed",
    generator_config: dict[str, Any] | None = None,
) -> str:
    fingerprint = content_hash(
        {
            "target": analysis.requested_target,
            "base_command": analysis.base_command,
            "help_text": analysis.help_text,
            "fields": [field.to_dict() for field in analysis.fields],
        }
    )
    episode = repository.upsert_episode(
        project_id,
        analysis.display_name,
        fingerprint,
        framework=analysis.framework,
        language="python" if analysis.requested_target.endswith(".py") else "unknown",
        analysis_schema=analysis.to_dict(),
        help_evidence=analysis.help_text,
        generator_config=generator_config or {},
        outcome=outcome,
        confirmation_status=confirmation_status,
        summary=f"Analysis for {analysis.display_name}",
    )
    return episode.episode_id
