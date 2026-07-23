from __future__ import annotations

import tempfile
from pathlib import Path

from .base import PlatformAdapter, SupportStatus


class MacOSPlatformAdapter(PlatformAdapter):
    key = "macos"
    display_name = "macOS Full Builder"
    role = "full-builder"
    support_status = "PARTIALLY SUPPORTED"
    package_formats = (".app", ".dmg", "wheel", "sdist")
    notes = (
        "Loopback-only operation is supported today; LAN pairing remains a later explicit approval gate.",
        "Code signing and notarization are planned but not claimed as supported in this foundation milestone.",
    )

    def native_data_dir(self, app_name: str = "CLI UI Forge") -> Path:
        return Path.home() / "Library" / "Application Support" / app_name

    def temp_dir(self) -> Path:
        return Path(tempfile.gettempdir())

    def _capabilities(self) -> dict[str, SupportStatus]:
        return {
            "paths": "SUPPORTED",
            "application_data_directories": "PARTIALLY SUPPORTED",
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
