from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path

HIGH_RISK_NAMES = {
    "dd",
    "mkfs",
    "fdisk",
    "parted",
    "shred",
    "wipefs",
    "shutdown",
    "reboot",
    "poweroff",
    "iptables",
    "nft",
    "userdel",
    "chown",
    "chmod",
    "rm",
}


def classify_command(command: list[str]) -> list[str]:
    warnings: list[str] = []
    if not command:
        return ["No executable was resolved."]
    executable = Path(command[0]).name.lower()
    if executable in HIGH_RISK_NAMES:
        warnings.append(
            f"High-risk executable detected: {executable}. Generated apps still require a per-run confirmation."
        )
    if executable == "sudo":
        warnings.append(
            "sudo cannot be handled safely inside the browser UI; run privileged workflows manually in a terminal."
        )
    warnings.append("The generated app uses subprocess with shell=False and never evaluates shell text.")
    warnings.append("Review every generated command before authorizing execution.")
    return warnings


def redact_sensitive(text: str) -> str:
    patterns = [
        (re.compile(r"(?i)(token|password|secret|api[_-]?key)\s*[:=]\s*([^\s,;]+)"), r"\1=[REDACTED]"),
        (re.compile(r"(?i)(authorization)\s*[:=]\s*(?:bearer\s+)?([^\r\n,;]+)"), r"\1=[REDACTED]"),
        (re.compile(r"(?i)(cookie)\s*[:=]\s*([^\r\n;]+)"), r"\1=[REDACTED]"),
        (re.compile(r"(?i)(bearer)\s+[A-Za-z0-9._~+/=-]+"), r"\1 [REDACTED]"),
        (re.compile(r"sk-[A-Za-z0-9_-]{16,}"), "[REDACTED_API_KEY]"),
        (re.compile(r"AKIA[0-9A-Z]{16}"), "[REDACTED_AWS_KEY]"),
        (
            re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
            "[REDACTED_PRIVATE_KEY]",
        ),
    ]
    redacted = text
    for pattern, replacement in patterns:
        redacted = pattern.sub(replacement, redacted)
    return redacted


def redact_mapping(values: Mapping[str, object]) -> dict[str, object]:
    redacted: dict[str, object] = {}
    sensitive_key = re.compile(r"(?i)(token|password|secret|api[_-]?key|authorization|private[_-]?key|cookie)")
    for key, value in values.items():
        if sensitive_key.search(key):
            redacted[key] = "[REDACTED]"
        elif isinstance(value, str):
            redacted[key] = redact_sensitive(value)
        elif isinstance(value, dict):
            redacted[key] = redact_mapping(value)
        elif isinstance(value, list):
            redacted[key] = [redact_sensitive(item) if isinstance(item, str) else item for item in value]
        else:
            redacted[key] = value
    return redacted
