from __future__ import annotations

import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal

SupportStatus = Literal["SUPPORTED", "PARTIALLY SUPPORTED", "COMPANION ONLY", "NOT TESTED", "UNSUPPORTED"]
PlatformRole = Literal["full-builder", "companion", "local-lite"]

CAPABILITY_NAMES = (
    "paths",
    "application_data_directories",
    "temporary_directories",
    "process_creation",
    "process_tree_cancellation",
    "file_permissions",
    "opening_urls",
    "desktop_shortcuts",
    "installer_behavior",
    "secret_storage",
    "notifications",
    "network_discovery",
    "firewall_guidance",
    "code_signing",
    "package_formats",
)


@dataclass(frozen=True)
class PlatformReport:
    platform_key: str
    display_name: str
    role: PlatformRole
    support_status: SupportStatus
    current_data_dir: str
    native_data_dir: str
    temp_dir: str
    loopback_default: bool
    lan_binding_default: bool
    capabilities: dict[str, SupportStatus]
    package_formats: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


class PlatformAdapter:
    key = "unknown"
    display_name = "Unknown"
    role: PlatformRole = "full-builder"
    support_status: SupportStatus = "NOT TESTED"
    loopback_default = True
    lan_binding_default = False
    package_formats: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    def native_data_dir(self, app_name: str = "CLI UI Forge") -> Path:
        return Path.home() / ".local" / "share" / _slug(app_name)

    def temp_dir(self) -> Path:
        return Path(tempfile.gettempdir())

    def capabilities(self) -> dict[str, SupportStatus]:
        values: dict[str, SupportStatus] = {name: "NOT TESTED" for name in CAPABILITY_NAMES}
        values.update(self._capabilities())
        return values

    def report(self, *, current_data_dir: Path) -> PlatformReport:
        return PlatformReport(
            platform_key=self.key,
            display_name=self.display_name,
            role=self.role,
            support_status=self.support_status,
            current_data_dir=str(current_data_dir),
            native_data_dir=str(self.native_data_dir()),
            temp_dir=str(self.temp_dir()),
            loopback_default=self.loopback_default,
            lan_binding_default=self.lan_binding_default,
            capabilities=self.capabilities(),
            package_formats=list(self.package_formats),
            notes=list(self.notes),
        )

    def _capabilities(self) -> dict[str, SupportStatus]:
        return {}


def _slug(value: str) -> str:
    return "-".join(part for part in value.lower().replace("_", "-").split() if part) or "cli-ui-forge"


def env_path(name: str, fallback: Path) -> Path:
    configured = os.environ.get(name)
    return Path(configured).expanduser() if configured else fallback
