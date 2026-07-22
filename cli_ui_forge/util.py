from __future__ import annotations

import html
import re
from pathlib import Path


SHELL_META = re.compile(r"[\x00\n\r]|(?:&&|\|\||[;`])")


def escape(value: object) -> str:
    return html.escape(str(value), quote=True)


def slugify(value: str) -> str:
    value = value.strip().lower()
    value = re.sub(r"[^a-z0-9]+", "-", value).strip("-")
    return value[:60] or "generated-cli-app"


def reject_shell_syntax(value: str) -> None:
    if SHELL_META.search(value):
        raise ValueError(
            "Shell control characters are not accepted. Enter one command without pipes, redirects, or command chaining."
        )


def ensure_within(child: Path, parent: Path) -> None:
    child_resolved = child.resolve()
    parent_resolved = parent.resolve()
    if child_resolved != parent_resolved and parent_resolved not in child_resolved.parents:
        raise ValueError(f"Refusing to write outside {parent_resolved}")
