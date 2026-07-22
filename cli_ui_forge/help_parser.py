from __future__ import annotations

import re
from collections import OrderedDict

from .models import CliField

OPTION_LINE = re.compile(
    r"^\s*(?P<flags>-(?:-|\w)[^\s]{0,80}(?:\s*,?\s*-(?:-|\w)[^\s]{0,80})*)"
    r"(?:\s+(?P<meta><[^>]+>|\[[^\]]+\]|[A-Z][A-Z0-9_\-]*))?"
    r"\s{2,}(?P<desc>.+?)\s*$"
)
POSITIONAL_LINE = re.compile(r"^\s*(?P<name>[A-Za-z0-9][A-Za-z0-9_-]*)\s{2,}(?P<desc>.+?)\s*$")
CHOICES = re.compile(r"\{([^{}]+)\}")
DEFAULT = re.compile(r"(?:default|defaults to)\s*[:=]?\s*([^.;,)]+)", re.I)


def _clean_flag(flag: str) -> str:
    return flag.strip().rstrip(",")


def _field_name(flags: list[str], fallback: str) -> str:
    candidates = [f for f in flags if f.startswith("--")]
    selected = candidates[0] if candidates else (flags[0] if flags else fallback)
    return selected.lstrip("-").replace("-", "_") or fallback


def _kind(meta: str, desc: str, choices: list[str]) -> str:
    text = f"{meta} {desc}".lower()
    if choices:
        return "choice"
    if not meta:
        return "boolean"
    if any(word in text for word in ("file", "folder", "directory", "path")):
        return "path"
    if any(word in text for word in ("integer", "count", "number", "port")) or meta in {"INT", "INTEGER"}:
        return "integer"
    if any(word in text for word in ("float", "decimal")) or meta == "FLOAT":
        return "float"
    return "text"


def parse_help(help_text: str) -> list[CliField]:
    fields: OrderedDict[str, CliField] = OrderedDict()
    continuation_for: str | None = None
    in_positional_section = False

    for raw_line in help_text.splitlines():
        line = raw_line.rstrip()
        stripped = line.strip().lower()
        if stripped in {"positional arguments:", "arguments:"}:
            in_positional_section = True
            continuation_for = None
            continue
        if stripped in {"options:", "optional arguments:"}:
            in_positional_section = False
            continuation_for = None
            continue
        match = OPTION_LINE.match(line)
        if match:
            in_positional_section = False
            flags_part = match.group("flags")
            # Preserve only actual option tokens; metavar fragments are handled separately.
            flags = re.findall(r"--?[A-Za-z0-9][A-Za-z0-9_-]*", flags_part)
            meta = (match.group("meta") or "").strip("<>[]")
            desc = match.group("desc").strip()
            choice_match = CHOICES.search(line)
            choices = [item.strip() for item in choice_match.group(1).split(",")] if choice_match else []
            name = _field_name(flags, f"option_{len(fields) + 1}")
            default_match = DEFAULT.search(desc)
            default = default_match.group(1).strip() if default_match else None
            field_kind = _kind(meta, desc, choices)
            fields[name] = CliField(
                name=name,
                flags=flags,
                kind=field_kind,  # type: ignore[arg-type]
                description=desc,
                required="required" in desc.lower(),
                choices=choices,
                default=default,
                metavar=meta,
            )
            continuation_for = name
        elif in_positional_section and (positional_match := POSITIONAL_LINE.match(line)):
            name = positional_match.group("name").strip().replace("-", "_")
            if name not in fields:
                desc = positional_match.group("desc").strip()
                fields[name] = CliField(
                    name=name,
                    kind=_kind(name.upper(), desc, []),  # type: ignore[arg-type]
                    description=desc,
                    required=True,
                    positional=True,
                    metavar=name.upper(),
                )
            continuation_for = name
        elif continuation_for and line.startswith(("      ", "\t")) and line.strip():
            fields[continuation_for].description += " " + line.strip()
        else:
            continuation_for = None

    if not fields:
        fields["arguments"] = CliField(
            name="arguments",
            kind="raw_args",
            description="Additional command-line arguments. They are parsed with shlex and passed directly without a shell.",
        )
    elif "arguments" not in fields:
        fields["arguments"] = CliField(
            name="arguments",
            kind="raw_args",
            description="Optional extra arguments not detected from the help output.",
        )

    return list(fields.values())
