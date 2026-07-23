from __future__ import annotations

from pathlib import Path

from .base import PlatformAdapter, SupportStatus, env_path


class LinuxPlatformAdapter(PlatformAdapter):
    key = "linux"
    display_name = "Linux Full Builder"
    role = "full-builder"
    support_status = "PARTIALLY SUPPORTED"
    package_formats = ("AppImage", ".deb", "Flatpak manifest", "wheel", "sdist")
    notes = (
        "Linux is a full-builder target, but desktop packaging and stronger sandbox providers are later milestones.",
        "Loopback-only operation remains the default.",
    )

    def native_data_dir(self, app_name: str = "CLI UI Forge") -> Path:
        return env_path("XDG_DATA_HOME", Path.home() / ".local" / "share") / "cli-ui-forge"

    def temp_dir(self) -> Path:
        return env_path("TMPDIR", Path("/tmp"))

    def _capabilities(self) -> dict[str, SupportStatus]:
        return {
            "paths": "SUPPORTED",
            "application_data_directories": "SUPPORTED",
            "temporary_directories": "SUPPORTED",
            "process_creation": "SUPPORTED",
            "process_tree_cancellation": "PARTIALLY SUPPORTED",
            "file_permissions": "SUPPORTED",
            "opening_urls": "SUPPORTED",
            "desktop_shortcuts": "PARTIALLY SUPPORTED",
            "installer_behavior": "SUPPORTED",
            "secret_storage": "NOT TESTED",
            "notifications": "NOT TESTED",
            "network_discovery": "UNSUPPORTED",
            "firewall_guidance": "PARTIALLY SUPPORTED",
            "code_signing": "NOT TESTED",
            "package_formats": "PARTIALLY SUPPORTED",
        }
