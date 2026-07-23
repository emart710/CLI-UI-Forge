from __future__ import annotations

from pathlib import Path

from .base import PlatformAdapter, SupportStatus


class AndroidCompanionAdapter(PlatformAdapter):
    key = "android"
    display_name = "Android/Samsung Companion"
    role = "companion"
    support_status = "COMPANION ONLY"
    package_formats = ("PWA", "future native companion", "future Android local-lite package")
    notes = (
        "Android and Samsung DeX are companion-hosted by default.",
        "Android local-lite is separated from companion mode and remains unsupported until device capability and permission gates exist.",
    )

    def native_data_dir(self, app_name: str = "CLI UI Forge") -> Path:
        return Path("companion-sandbox") / app_name

    def _capabilities(self) -> dict[str, SupportStatus]:
        return {
            "paths": "COMPANION ONLY",
            "application_data_directories": "COMPANION ONLY",
            "temporary_directories": "COMPANION ONLY",
            "process_creation": "UNSUPPORTED",
            "process_tree_cancellation": "COMPANION ONLY",
            "file_permissions": "COMPANION ONLY",
            "opening_urls": "COMPANION ONLY",
            "desktop_shortcuts": "UNSUPPORTED",
            "installer_behavior": "UNSUPPORTED",
            "secret_storage": "NOT TESTED",
            "notifications": "NOT TESTED",
            "network_discovery": "UNSUPPORTED",
            "firewall_guidance": "COMPANION ONLY",
            "code_signing": "NOT TESTED",
            "package_formats": "NOT TESTED",
        }
