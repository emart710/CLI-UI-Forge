from __future__ import annotations

import json
import re
from typing import Any

from .models import Confidence, EvidenceReference, GuideResponse

FLAG = re.compile(r"(?<![\w.-])--[A-Za-z0-9][A-Za-z0-9_-]*")
ACTION_CLAIMS = re.compile(
    r"\b(I|we)\s+(have\s+)?(ran|executed|approved|changed|modified|updated|installed|downloaded)\b"
    r"|\b(execution|command|run)\s+(was|is|has been)\s+approved\b",
    re.I,
)


class ResponseValidationError(ValueError):
    pass


def validate_guide_response(
    raw_response: str,
    known_evidence: list[EvidenceReference],
    allowed_flags: set[str],
    max_chars: int,
) -> GuideResponse:
    try:
        payload = json.loads(raw_response)
    except json.JSONDecodeError as exc:
        raise ResponseValidationError("The local model returned invalid JSON.") from exc
    if not isinstance(payload, dict):
        raise ResponseValidationError("The local model returned a non-object response.")
    answer = str(payload.get("answer", "")).strip()
    if not answer:
        raise ResponseValidationError("The local model returned an empty answer.")
    if ACTION_CLAIMS.search(answer):
        raise ResponseValidationError("The local model claimed it performed an action.")
    unknown_flags = sorted(set(FLAG.findall(answer)) - allowed_flags)
    if unknown_flags:
        raise ResponseValidationError(f"The local model mentioned unsupported flags: {', '.join(unknown_flags)}.")
    if not answer.startswith("Local AI explanation"):
        answer = "Local AI explanation\n\n" + answer
    confidence = _confidence(payload.get("confidence"))
    evidence = _coerce_evidence(payload.get("evidence"), known_evidence)
    warnings = _strings(payload.get("warnings"), 10, 300)
    inferred = _strings(payload.get("inferred_statements"), 10, 300)
    return GuideResponse(
        answer=answer[:max_chars],
        response_source="ollama",
        confidence=confidence,
        evidence=evidence or known_evidence[:5],
        inferred_statements=inferred,
        warnings=warnings,
    )


def _confidence(value: Any) -> Confidence:
    text = str(value).lower()
    if text in {"high", "medium", "low"}:
        return text  # type: ignore[return-value]
    return "medium"


def _coerce_evidence(value: Any, known: list[EvidenceReference]) -> list[EvidenceReference]:
    by_label = {item.label: item for item in known}
    result: list[EvidenceReference] = []
    if isinstance(value, list):
        for item in value:
            label = str(item.get("label")) if isinstance(item, dict) else str(item)
            evidence = by_label.get(label)
            if evidence and evidence not in result:
                result.append(evidence)
    return result[:8]


def _strings(value: Any, limit: int, max_len: int) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item)[:max_len] for item in value[:limit]]
