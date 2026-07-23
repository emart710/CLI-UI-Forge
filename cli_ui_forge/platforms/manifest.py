from __future__ import annotations

from typing import Any, Mapping

PLATFORM_MANIFEST_SCHEMA_VERSION = "1.0"

REQUIREMENT_KEYS = (
    "subprocess",
    "git",
    "repository_scan",
    "network",
    "filesystem_read",
    "filesystem_write",
    "elevated_privileges",
    "long_running_process",
    "desktop_integration",
)

TARGET_KEYS = ("macos", "windows", "linux", "ios", "ipados", "android", "android_local_lite")
TARGET_VALUES = {"full-local", "desktop-hosted-web", "companion-hosted", "pwa", "android-local-lite", "unsupported"}


def platform_manifest_for_schema(schema: Mapping[str, Any]) -> dict[str, Any]:
    requires = _requirements(schema)
    targets, reasons = _targets(requires)
    return {
        "schema_version": PLATFORM_MANIFEST_SCHEMA_VERSION,
        "requires": requires,
        "targets": targets,
        "reasons": reasons,
    }


def validate_platform_capability_manifest(payload: Mapping[str, Any]) -> dict[str, Any]:
    if payload.get("schema_version") != PLATFORM_MANIFEST_SCHEMA_VERSION:
        raise ValueError("Unsupported platform capability manifest version.")
    raw_requires = payload.get("requires")
    raw_targets = payload.get("targets")
    raw_reasons = payload.get("reasons", {})
    if not isinstance(raw_requires, Mapping):
        raise ValueError("Platform capability manifest requires must be an object.")
    if not isinstance(raw_targets, Mapping):
        raise ValueError("Platform capability manifest targets must be an object.")
    if not isinstance(raw_reasons, Mapping):
        raise ValueError("Platform capability manifest reasons must be an object.")
    requires = {key: bool(raw_requires.get(key, False)) for key in REQUIREMENT_KEYS}
    targets: dict[str, str] = {}
    for key in TARGET_KEYS:
        value = raw_targets.get(key)
        if not isinstance(value, str) or value not in TARGET_VALUES:
            raise ValueError(f"Invalid platform target for {key}.")
        targets[key] = value
    if requires["elevated_privileges"] and any(value != "unsupported" for value in targets.values()):
        raise ValueError("Elevated-privilege manifests must mark every target unsupported.")
    heavy = any(
        requires[key]
        for key in (
            "subprocess",
            "git",
            "repository_scan",
            "filesystem_write",
            "elevated_privileges",
            "long_running_process",
            "desktop_integration",
        )
    )
    if heavy:
        for key in ("ios", "ipados", "android"):
            if targets[key] not in {"companion-hosted", "unsupported"}:
                raise ValueError(f"Heavy host capabilities cannot run directly on {key}.")
    reasons: dict[str, list[str]] = {}
    for key, value in raw_reasons.items():
        if not isinstance(key, str):
            raise ValueError("Platform capability reason keys must be strings.")
        if isinstance(value, str):
            reasons[key] = [value]
        elif isinstance(value, list) and all(isinstance(item, str) for item in value):
            reasons[key] = list(value)
        else:
            raise ValueError(f"Platform capability reasons for {key} must be strings.")
    return {
        "schema_version": PLATFORM_MANIFEST_SCHEMA_VERSION,
        "requires": requires,
        "targets": targets,
        "reasons": reasons,
    }


def _requirements(schema: Mapping[str, Any]) -> dict[str, bool]:
    commands = [item for item in schema.get("commands", []) if isinstance(item, Mapping)]
    permissions = {str(item) for item in schema.get("permissions", []) if isinstance(item, str)}
    services = [item for item in schema.get("services", []) if isinstance(item, Mapping)]
    arguments = [
        argument for command in commands for argument in command.get("arguments", []) if isinstance(argument, Mapping)
    ]
    file_kinds = {"path", "file", "directory", "raw_args"}
    subprocess_required = any(bool(command.get("base_command")) for command in commands)
    filesystem_required = subprocess_required or any(str(argument.get("kind")) in file_kinds for argument in arguments)
    network_required = "approve_network" in permissions or any(bool(service.get("network")) for service in services)
    return {
        "subprocess": subprocess_required,
        "git": "approve_git_clone" in permissions or "git" in permissions,
        "repository_scan": "repository_scan" in permissions,
        "network": network_required,
        "filesystem_read": filesystem_required or bool(schema.get("file_inputs")),
        "filesystem_write": subprocess_required or "filesystem_write" in permissions,
        "elevated_privileges": "elevated_privileges" in permissions or "host_modification" in permissions,
        "long_running_process": any(bool(command.get("long_running")) for command in commands),
        "desktop_integration": "desktop_integration" in permissions,
    }


def _targets(requires: Mapping[str, bool]) -> tuple[dict[str, str], dict[str, list[str]]]:
    heavy = any(
        requires.get(key, False)
        for key in (
            "subprocess",
            "git",
            "repository_scan",
            "filesystem_write",
            "elevated_privileges",
            "long_running_process",
            "desktop_integration",
        )
    )
    targets = {
        "macos": "full-local",
        "windows": "full-local",
        "linux": "full-local",
        "ios": "companion-hosted" if heavy else "pwa",
        "ipados": "companion-hosted" if heavy else "pwa",
        "android": "companion-hosted" if heavy else "pwa",
        "android_local_lite": "unsupported",
    }
    reasons: dict[str, list[str]] = {
        "macos": ["Full-builder platform can satisfy declared local capabilities after user approval."],
        "windows": ["Full-builder target; support remains not claimed until Windows CI and real-machine smoke pass."],
        "linux": ["Full-builder platform can satisfy declared local capabilities after user approval."],
        "android_local_lite": [
            "Android local-lite remains unsupported until explicit device capability, storage permission, and packaged-command gates exist."
        ],
    }
    if heavy:
        companion_reason = "Requires an approved full-builder host for subprocess, repository, filesystem-write, or desktop capabilities."
        reasons["ios"] = [companion_reason]
        reasons["ipados"] = [companion_reason]
        reasons["android"] = [companion_reason]
    else:
        pwa_reason = "No heavy host capability is declared; a PWA companion can present the workflow."
        reasons["ios"] = [pwa_reason]
        reasons["ipados"] = [pwa_reason]
        reasons["android"] = [pwa_reason]
    if requires.get("elevated_privileges", False):
        for key in ("macos", "windows", "linux", "ios", "ipados", "android", "android_local_lite"):
            targets[key] = "unsupported"
            reasons.setdefault(key, []).append("Elevated privileges are not supported by the current generator.")
    return targets, reasons
