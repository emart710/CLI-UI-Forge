from __future__ import annotations

from .base import CAPABILITY_NAMES, PlatformAdapter, PlatformReport
from .manifest import (
    PLATFORM_MANIFEST_SCHEMA_VERSION,
    platform_manifest_for_schema,
    validate_platform_capability_manifest,
)
from .registry import current_platform_adapter, current_platform_report, platform_adapters

__all__ = [
    "CAPABILITY_NAMES",
    "PLATFORM_MANIFEST_SCHEMA_VERSION",
    "PlatformAdapter",
    "PlatformReport",
    "current_platform_adapter",
    "current_platform_report",
    "platform_adapters",
    "platform_manifest_for_schema",
    "validate_platform_capability_manifest",
]
