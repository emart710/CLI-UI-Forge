from __future__ import annotations

from pathlib import Path

from .base import PlatformAdapter, SupportStatus


class IOSCompanionAdapter(PlatformAdapter):
    key = "ios"
    display_name = "iPhone/iPad Companion"
    role = "companion"
    support_status = "COMPANION ONLY"
    package_formats = ("PWA", "future native companion")
    notes = (
        "iOS and iPadOS are companion-hosted targets for repository browsing, approvals, logs, previews, and Second Brain access.",
        "Heavy subprocess, Git, repository scan, and packaging work must run on an approved full-builder host.",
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
