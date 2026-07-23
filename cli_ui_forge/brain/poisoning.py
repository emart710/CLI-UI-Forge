from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from cli_ui_forge.safety import redact_mapping, redact_sensitive

SAFE_PROMOTION_TRUST = {"system_verified", "test_verified", "user_confirmed"}
UNTRUSTED_TRUST = {"untrusted_application_content", "model_inferred", "third_party_research"}


def normalize_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    return redact_mapping(payload)


def contains_secret(value: object) -> bool:
    if isinstance(value, str):
        redacted = redact_sensitive(value)
        return redacted != value
    if isinstance(value, Mapping):
        return any(contains_secret(item) for item in value.values())
    if isinstance(value, list):
        return any(contains_secret(item) for item in value)
    return False


def classify_candidate_trust(trust_level: str, evidence_count: int, has_counterexamples: bool) -> tuple[str, list[str]]:
    risks: list[str] = []
    if trust_level in UNTRUSTED_TRUST:
        risks.append("Untrusted or model-derived evidence cannot be promoted directly.")
    if evidence_count < 2:
        risks.append("A semantic lesson needs repeated evidence or explicit user approval.")
    if has_counterexamples:
        risks.append("Counterexamples must be reviewed before promotion.")
    status = "quarantined" if trust_level == "untrusted_application_content" else "candidate"
    return status, risks


def assert_promotable(trust_level: str, supporting_count: int, explicit_user_approval: bool) -> None:
    if contains_secret({"trust_level": trust_level}):
        raise ValueError("Secret-containing memories cannot be promoted.")
    if trust_level not in SAFE_PROMOTION_TRUST:
        raise ValueError("Only system, test, or user-confirmed evidence can be promoted.")
    if supporting_count < 2 and not explicit_user_approval:
        raise ValueError("Promotion requires repeated support or explicit user approval.")
