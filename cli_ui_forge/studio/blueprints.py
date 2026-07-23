from __future__ import annotations

from cli_ui_forge.util import slugify

from .models import AppCapabilitySchema, BlueprintProposal, RepoXrayReport


def generate_blueprints(schema: AppCapabilitySchema, xray: RepoXrayReport) -> list[BlueprintProposal]:
    command_names = [command.name for command in schema.commands]
    primary = command_names[0] if command_names else "inspect source"
    permissions = schema.permissions
    risks = schema.risks
    return [
        BlueprintProposal(
            blueprint_id="simple",
            name="Simple command wrapper",
            description="A minimal reliable form around the primary command.",
            intended_user="A user who wants the safest first working desktop wrapper.",
            screen_map=["Run", "Output", "Settings"],
            navigation=["Run", "History", "Settings"],
            main_workflows=[f"Configure and run {primary}", "Review command preview", "Read captured output"],
            commands_mapped=command_names[:1],
            commands_not_yet_mapped=command_names[1:],
            components=["validated form", "command preview", "run approval", "output viewer", "history list"],
            permissions=permissions,
            risks=risks,
            packaging_estimate="small portable web wrapper",
            testing_plan=["schema validation", "command preview equivalence", "secret redaction"],
            accessibility_plan=["semantic labels", "keyboard run flow", "visible focus"],
            expected_build_complexity="low",
            features_deferred=["visual layout editor", "multi-command dashboard"],
            mock_preview=f"Run {primary} -> preview -> approve -> output",
        ),
        BlueprintProposal(
            blueprint_id="professional",
            name="Professional workflow app",
            description="A polished app with navigation, documentation, history and settings.",
            intended_user="A daily user who needs repeatable workflows and clearer status.",
            screen_map=["Dashboard", "Workflows", "Results", "Docs", "Settings"],
            navigation=["Dashboard", "Workflows", "History", "Docs", "Settings"],
            main_workflows=[f"Launch {len(command_names)} mapped workflow(s)", "Save presets", "Inspect failures"],
            commands_mapped=command_names,
            commands_not_yet_mapped=[],
            components=["sidebar", "workflow cards", "forms", "results table", "logs", "settings"],
            permissions=permissions,
            risks=risks,
            packaging_estimate="medium desktop app with app-library metadata",
            testing_plan=["schema validation", "navigation test", "workflow smoke", "keyboard path"],
            accessibility_plan=["landmarks", "button labels", "status live regions", "contrast checks"],
            expected_build_complexity="medium",
            features_deferred=["automation queue", "advanced dashboards"],
            mock_preview=f"Dashboard showing {len(command_names)} workflow(s) and last run status",
        ),
        BlueprintProposal(
            blueprint_id="advanced",
            name="Advanced studio dashboard",
            description="A dashboard-oriented app for complex projects, queues, logs and future automation.",
            intended_user="A power user managing long-running or multi-step project workflows.",
            screen_map=["Overview", "Commands", "Queue", "Logs", "Files", "Automation", "Settings"],
            navigation=["Overview", "Commands", "Queue", "Logs", "Files", "Automation"],
            main_workflows=["Manage command queue", "Track progress", "Compare outputs", "Review build memory"],
            commands_mapped=command_names,
            commands_not_yet_mapped=[],
            components=["dashboard cards", "queue", "live log viewer", "file table", "charts", "confirm dialogs"],
            permissions=permissions,
            risks=risks,
            packaging_estimate="larger generated app with multiple screens",
            testing_plan=["workflow tests", "cancel/retry tests", "log redaction", "responsive layout"],
            accessibility_plan=["skip links", "focus order", "live log summaries", "reduced motion"],
            expected_build_complexity="high",
            features_deferred=["unapproved network automation", "plugin SDK"],
            mock_preview=f"Advanced dashboard for {slugify(xray.project_id)} with queue and live output",
        ),
    ]
