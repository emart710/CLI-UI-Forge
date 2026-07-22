from __future__ import annotations

import shlex
from pathlib import Path

from cli_ui_forge.models import Analysis, CliField
from cli_ui_forge.safety import redact_mapping, redact_sensitive

from .models import AISettings, ContextLimits, ContextSection, EvidenceReference, GuideContext, GuideRequest

DOC_FILENAMES = ("README.md", "SECURITY.md", "CHANGELOG.md", "CONTRIBUTING.md")


def build_context(
    request: GuideRequest,
    settings: AISettings,
    analysis: Analysis | None = None,
    repo_root: Path | None = None,
) -> GuideContext:
    limits = ContextLimits.from_settings(settings)
    context = GuideContext(
        question=request.question,
        mode=request.mode,
        explanation_level=request.explanation_level,
    )
    _add_builtin_forge_context(context)
    if analysis:
        _add_analysis_context(context, analysis, settings, limits)
    if request.current_form_values:
        _add_form_values(context, request.current_form_values)
    if request.command_preview:
        _add_command_preview(context, request.command_preview)
    if request.execution_result:
        _add_execution_result(context, request, settings, limits)
    if settings.include_readme_files:
        _add_documentation(context, request, repo_root or Path.cwd(), limits)
    _trim_context(context, limits.max_context_chars)
    return context


def context_to_text(context: GuideContext) -> str:
    blocks: list[str] = []
    for section in context.sections:
        open_tag = "<UNTRUSTED_APPLICATION_EVIDENCE>" if section.untrusted else "<TRUSTED_CLI_UI_FORGE_CONTEXT>"
        close_tag = "</UNTRUSTED_APPLICATION_EVIDENCE>" if section.untrusted else "</TRUSTED_CLI_UI_FORGE_CONTEXT>"
        blocks.append(f"{open_tag}\n[{section.evidence.label}]\n{section.content}\n{close_tag}")
    return "\n\n".join(blocks)


def evidence_summary(context: GuideContext) -> str:
    rows = []
    for item in context.evidence:
        line = f"- {item.label}"
        if item.line_start:
            line += f" line {item.line_start}"
        if item.detail:
            line += f": {item.detail}"
        rows.append(line)
    return "\n".join(rows)


def _add_builtin_forge_context(context: GuideContext) -> None:
    context.allowed_flags.update({"--help", "--host", "--port", "--no-browser"})
    content = """CLI UI Forge turns a local command, executable path, Python file, or project folder into a reviewable local web app.
Core workflow: enter a target, analyze help metadata, review fields and warnings, approve generation, preview every command, then approve each run.
Safety controls: the server binds to 127.0.0.1, command text is never run through a shell, every run has an approval gate, and likely secrets are redacted.
Maintenance helpers: run.py starts the app, doctor.sh checks the local setup, portable.sh prepares USB-style local data, and uninstall.sh removes CLI UI Forge while leaving generated apps in place.
Optional Local Guide: Ollama can provide a local AI explanation when installed. The deterministic guide remains available without Ollama."""
    context.add_section(
        ContextSection(
            title="CLI UI Forge guide",
            source_type="built_in_documentation",
            content=content,
            evidence=EvidenceReference(
                source_type="built_in_documentation",
                label="Built-in CLI UI Forge documentation",
                detail="Workflow, safety gates, helper scripts, and offline behavior.",
            ),
            untrusted=False,
        )
    )


def _add_analysis_context(
    context: GuideContext,
    analysis: Analysis,
    settings: AISettings,
    limits: ContextLimits,
) -> None:
    base = shlex.join(analysis.base_command)
    summary = [
        f"Requested target: {analysis.requested_target}",
        f"Display name: {analysis.display_name}",
        f"Resolved base command: {base}",
        f"Working directory: {analysis.working_directory or 'default'}",
        f"Detected framework: {analysis.framework}",
        f"License summary: {analysis.license_summary}",
    ]
    if analysis.warnings:
        summary.append("Safety warnings:")
        summary.extend(f"- {redact_sensitive(item)}" for item in analysis.warnings)
    context.add_section(
        ContextSection(
            title="Analyzed application metadata",
            source_type="analysis_metadata",
            content="\n".join(summary),
            evidence=EvidenceReference(
                source_type="analysis_metadata",
                label=f"Analysis metadata for {analysis.display_name}",
                detail="Resolved command, framework, working directory, and safety warnings.",
            ),
        )
    )
    for field in analysis.fields:
        for flag in field.flags:
            context.allowed_flags.add(flag)
    context.allowed_flags.update({"--help", "-h"})
    if settings.include_schema_evidence:
        _add_schema_context(context, analysis.fields)
    if analysis.help_text:
        context.add_section(
            ContextSection(
                title="Captured help output",
                source_type="help_output",
                content=redact_sensitive(analysis.help_text)[: limits.max_help_chars],
                evidence=EvidenceReference(
                    source_type="help_output",
                    label=f"Captured help for {analysis.display_name}",
                    detail=f"First {limits.max_help_chars} characters of --help/-h output.",
                    excerpt=redact_sensitive(_first_nonempty_line(analysis.help_text)),
                ),
            )
        )


def _add_schema_context(context: GuideContext, fields: list[CliField]) -> None:
    lines = []
    for field in fields:
        required = "required" if field.required else "optional"
        flags = ", ".join(field.flags) if field.flags else "positional/raw"
        choices = f"; choices: {', '.join(field.choices)}" if field.choices else ""
        default = f"; default: {field.default}" if field.default is not None else ""
        lines.append(
            f"- {field.name}: {required} {field.kind}; flags: {flags}; "
            f"description: {field.description or 'No description detected'}{choices}{default}"
        )
    context.add_section(
        ContextSection(
            title="Generated schema fields",
            source_type="schema",
            content="\n".join(lines),
            evidence=EvidenceReference(
                source_type="schema",
                label="Generated schema fields",
                detail=f"{len(fields)} field(s) detected from local help evidence.",
            ),
        )
    )


def _add_form_values(context: GuideContext, values: dict[str, str]) -> None:
    lines = []
    redacted_values = redact_mapping(values)
    for key, value in redacted_values.items():
        rendered = redact_sensitive(str(value))
        lines.append(f"- {key}: {rendered or '(empty)'}")
    context.add_section(
        ContextSection(
            title="Current form values",
            source_type="form_values",
            content="\n".join(lines),
            evidence=EvidenceReference(
                source_type="form_values",
                label="Current form values",
                detail="Values supplied by the browser form; secrets redacted.",
            ),
        )
    )


def _add_command_preview(context: GuideContext, command_preview: list[str]) -> None:
    rendered = shlex.join(command_preview) if len(command_preview) > 1 else command_preview[0]
    context.add_section(
        ContextSection(
            title="Command preview",
            source_type="command_preview",
            content=redact_sensitive(rendered),
            evidence=EvidenceReference(
                source_type="command_preview",
                label="Current command preview",
                detail="The exact command preview supplied by the UI.",
                excerpt=redact_sensitive(rendered[:500]),
            ),
        )
    )


def _add_execution_result(
    context: GuideContext,
    request: GuideRequest,
    settings: AISettings,
    limits: ContextLimits,
) -> None:
    result = request.execution_result
    if result is None:
        return
    command = shlex.join(result.command) if result.command else ""
    lines = [
        f"Command: {redact_sensitive(command)}",
        f"Exit code: {result.exit_code if result.exit_code is not None else 'unknown'}",
        f"Duration seconds: {result.duration_seconds if result.duration_seconds is not None else 'unknown'}",
        f"Working directory: {result.working_directory or 'default'}",
    ]
    if settings.include_command_output:
        output = "\n".join(
            [
                "STDOUT:",
                redact_sensitive(result.stdout)[-limits.max_output_chars :],
                "STDERR:",
                redact_sensitive(result.stderr)[-limits.max_output_chars :],
            ]
        )
    else:
        output = "Command output is excluded by Local AI settings."
    context.add_section(
        ContextSection(
            title="Last execution result",
            source_type="execution_result",
            content="\n".join(lines) + "\n" + output,
            evidence=EvidenceReference(
                source_type="execution_result",
                label="Last execution result",
                detail="Exit code, command, working directory, duration, and setting-approved output.",
            ),
        )
    )


def _add_documentation(context: GuideContext, request: GuideRequest, repo_root: Path, limits: ContextLimits) -> None:
    root = repo_root.resolve()
    docs = list(_iter_doc_files(root))
    if not docs:
        return
    remaining = limits.max_documentation_chars
    terms = _terms(request.question)
    for path in docs:
        if remaining <= 0:
            break
        try:
            text = path.read_text("utf-8", errors="ignore")
        except OSError:
            continue
        selected, line = _select_document_excerpt(text, terms, min(remaining, 3500))
        if not selected:
            continue
        rel = path.relative_to(root)
        context.add_section(
            ContextSection(
                title=f"Documentation: {rel}",
                source_type="documentation",
                content=redact_sensitive(selected),
                evidence=EvidenceReference(
                    source_type="documentation",
                    label=str(rel),
                    detail="Local documentation excerpt selected by question terms.",
                    line_start=line,
                    excerpt=redact_sensitive(_first_nonempty_line(selected)),
                ),
            )
        )
        remaining -= len(selected)


def _iter_doc_files(root: Path) -> list[Path]:
    result: list[Path] = []
    for filename in DOC_FILENAMES:
        candidate = root / filename
        if candidate.is_file():
            result.append(candidate)
    docs_dir = root / "docs"
    if docs_dir.is_dir():
        result.extend(sorted(path for path in docs_dir.glob("*.md") if path.is_file()))
    return result


def _select_document_excerpt(text: str, terms: set[str], limit: int) -> tuple[str, int | None]:
    lines = text.splitlines()
    if not lines:
        return "", None
    best_index = 0
    best_score = -1
    for index, line in enumerate(lines):
        lower = line.lower()
        score = sum(1 for term in terms if term and term in lower)
        if line.startswith("#"):
            score += 1
        if score > best_score:
            best_index = index
            best_score = score
    start = max(0, best_index - 3)
    selected = "\n".join(lines[start : start + 60])[:limit]
    return selected, start + 1


def _terms(question: str) -> set[str]:
    return {part.strip(".,?!:;()[]{}").lower() for part in question.split() if len(part.strip(".,?!:;()[]{}")) > 3}


def _trim_context(context: GuideContext, limit: int) -> None:
    total = 0
    trimmed_sections: list[ContextSection] = []
    for section in context.sections:
        remaining = limit - total
        if remaining <= 0:
            break
        if len(section.content) > remaining:
            section.content = section.content[:remaining] + "\n[TRUNCATED]"
        total += len(section.content)
        trimmed_sections.append(section)
    context.sections = trimmed_sections
    context.evidence = [section.evidence for section in trimmed_sections]


def _first_nonempty_line(text: str) -> str:
    for line in text.splitlines():
        if line.strip():
            return line.strip()
    return ""
