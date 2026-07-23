from __future__ import annotations

import shlex

from cli_ui_forge.models import Analysis, CliField

from .models import EvidenceReference, GuideContext, GuideRequest, GuideResponse


def is_simple_question(question: str) -> bool:
    text = question.lower()
    return any(
        needle in text
        for needle in (
            "how do i",
            "required",
            "fill",
            "beginner",
            "example",
            "command",
            "preview",
            "fail",
            "exit code",
            "safety",
            "danger",
            "desktop",
            "portable",
            "doctor",
            "uninstall",
            "rerun",
            "regenerate",
        )
    )


def build_fallback_response(
    request: GuideRequest,
    context: GuideContext,
    analysis: Analysis | None = None,
    warning: str = "",
) -> GuideResponse:
    question = request.question.lower()
    if request.mode == "error_explainer" or "fail" in question or "exit code" in question:
        answer = _error_answer(request)
    elif request.mode == "form_assistant" or "field" in question or "fill" in question or "required" in question:
        answer = _form_answer(request, analysis)
    elif analysis and (request.mode == "analyzed_application" or "app" in question or "application" in question):
        answer = _analysis_answer(request, analysis)
    elif request.mode == "documentation_assistant":
        answer = _documentation_answer(context)
    else:
        answer = _forge_answer(request)
    memory_note = _memory_note(request, context)
    if memory_note:
        answer = answer + "\n" + memory_note
    warnings = [warning] if warning else []
    if request.explanation_level == "beginner":
        confidence = "high" if analysis or request.mode == "forge_guide" else "medium"
    else:
        confidence = "medium" if warning else "high"
    return GuideResponse(
        answer="Built-in deterministic explanation\n\n" + answer,
        response_source="deterministic_fallback",
        confidence=confidence,  # type: ignore[arg-type]
        evidence=context.evidence[:8] or [_builtin_evidence()],
        inferred_statements=[],
        warnings=warnings,
    )


def _forge_answer(request: GuideRequest) -> str:
    text = request.question.lower()
    if "desktop" in text or "generate" in text or "wrapper" in text:
        return (
            "To create a desktop app, enter a local command or path, run analysis, review the detected fields and "
            "warnings, check the approval box, and create the app. The generated wrapper has its own launcher and still "
            "previews the exact command before every run."
        )
    if "portable" in text or "usb" in text:
        return (
            "Portable mode is prepared with `portable.sh`. It creates a local data folder beside the checkout so the app "
            "can keep generated wrappers and state with the copied folder."
        )
    if "doctor" in text:
        return (
            "`doctor.sh` checks Python, desktop-entry paths, and the optional Ollama setup. Missing Ollama support does "
            "not stop CLI UI Forge from analyzing or generating wrappers."
        )
    if "uninstall" in text or "remove" in text:
        return (
            "`uninstall.sh` removes the installed CLI UI Forge files and launcher. Generated apps are left in place unless "
            "you put them inside the install directory."
        )
    if request.explanation_level == "beginner":
        return (
            "Start by typing the command you want a form for, like `nmap` or a path to a Python file. Click Analyze app, "
            "read the fields and warnings, then approve generation only if the command is one you are allowed to run."
        )
    return (
        "CLI UI Forge works in a review loop: resolve a target, capture help output, build a field schema, show safety "
        "warnings, require generation approval, then create a local wrapper that previews and approves each run."
    )


def _analysis_answer(request: GuideRequest, analysis: Analysis) -> str:
    required = [field for field in analysis.fields if field.required]
    optional = [field for field in analysis.fields if not field.required and field.kind != "raw_args"]
    lines = [
        f"This wrapper is for `{analysis.display_name}`.",
        f"The resolved base command is `{shlex.join(analysis.base_command)}`.",
        f"The detected framework is `{analysis.framework}`.",
    ]
    if required:
        lines.append("Required inputs: " + ", ".join(_field_label(field) for field in required) + ".")
    else:
        lines.append("No required options were detected from the local help/schema evidence.")
    if optional:
        lines.append("Optional inputs include: " + ", ".join(_field_label(field) for field in optional[:8]) + ".")
    if analysis.warnings:
        lines.append("Important safety notes: " + " ".join(analysis.warnings[:2]))
    example = _example_command(analysis)
    if request.explanation_level == "beginner":
        lines.append(f"Beginner example: start with `{example}`, then only add options you understand.")
    else:
        lines.append(f"Example command: `{example}`.")
    if request.explanation_level == "technical":
        lines.append("Argument values are appended as separate subprocess arguments with `shell=False`.")
    return "\n".join(lines)


def _form_answer(request: GuideRequest, analysis: Analysis | None) -> str:
    if not analysis:
        if request.command_preview:
            return f"The current command preview is `{shlex.join(request.command_preview)}`. Review it before approving a run."
        return "No analyzed form is loaded yet. Analyze a command first, then ask about its fields."
    lines = []
    required = [field for field in analysis.fields if field.required]
    if required:
        lines.append("Fill these required fields first: " + ", ".join(_field_label(field) for field in required) + ".")
    else:
        lines.append("The generated schema does not mark any detected field as required.")
    for field in analysis.fields[:10]:
        if field.kind == "raw_args":
            lines.append(
                f"- `{field.name}`: extra advanced arguments. Leave it blank unless you know the exact argument text."
            )
        else:
            lines.append(f"- `{field.name}`: {field.description or 'No description was detected.'}")
    if request.current_form_values:
        filled = [name for name, value in request.current_form_values.items() if value]
        if filled:
            lines.append("Currently filled: " + ", ".join(filled) + ".")
    if request.command_preview:
        lines.append(f"Current command preview: `{shlex.join(request.command_preview)}`.")
    return "\n".join(lines)


def _error_answer(request: GuideRequest) -> str:
    result = request.execution_result
    if result is None:
        return (
            "I do not have a recorded failed run yet. Run the command through the preview/approval flow, then ask again "
            "with the exit code and output available."
        )
    exit_code = result.exit_code
    lines = [f"The command exited with code `{exit_code}`."]
    if exit_code == 0:
        lines.append("Exit code 0 usually means the process succeeded, even if the output still needs review.")
    else:
        lines.append(
            "A nonzero exit code means the program reported a problem. Check the required fields, paths, permissions, and stderr text."
        )
    if result.stderr:
        lines.append(
            "Stderr was present, so it is likely the best first clue. Sensitive values are redacted before the guide uses it."
        )
    if result.command:
        lines.append(f"Command reviewed: `{shlex.join(result.command)}`.")
    lines.append(
        "CLI UI Forge will not retry automatically; adjust the form and approve a new preview when you are ready."
    )
    return "\n".join(lines)


def _documentation_answer(context: GuideContext) -> str:
    docs = [item for item in context.evidence if item.source_type == "documentation"]
    if not docs:
        return (
            "No matching local documentation excerpt was found. The built-in guide can still explain the main workflow."
        )
    return "I found matching local documentation in: " + ", ".join(item.label for item in docs[:6]) + "."


def _memory_note(request: GuideRequest, context: GuideContext) -> str:
    text = request.question.lower()
    asks_for_experience = any(
        needle in text
        for needle in (
            "before",
            "usually",
            "learn",
            "learned",
            "skill",
            "fix",
            "previous",
            "similar",
            "why did you choose",
        )
    )
    if not asks_for_experience:
        return ""
    if not any(item.source_type == "second_brain_memory" for item in context.evidence):
        return ""
    return (
        "Previous project experience: I found matching Second Brain memories. Treat them as separate evidence from the "
        "current app, and review the Why this answer? panel for provenance."
    )


def _field_label(field: CliField) -> str:
    if field.flags:
        return f"`{field.name}` ({', '.join(field.flags)})"
    return f"`{field.name}`"


def _example_command(analysis: Analysis) -> str:
    command = list(analysis.base_command)
    for field in analysis.fields:
        if not field.required:
            continue
        value = _example_value(field)
        if field.kind == "boolean" and field.flags:
            command.append(field.flags[0])
        elif field.positional:
            command.append(value)
        elif field.flags:
            command.extend([field.flags[0], value])
    if len(command) == len(analysis.base_command):
        command.extend(["--help"])
    return shlex.join(command)


def _example_value(field: CliField) -> str:
    if field.choices:
        return field.choices[0]
    if field.kind == "integer":
        return "1"
    if field.kind == "float":
        return "1.0"
    if field.kind == "path":
        return "example.txt"
    return field.metavar.lower() if field.metavar else "example"


def _builtin_evidence() -> EvidenceReference:
    return EvidenceReference(
        source_type="built_in_documentation",
        label="Built-in CLI UI Forge documentation",
        detail="Deterministic local guide templates.",
    )
