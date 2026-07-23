from __future__ import annotations

from pathlib import Path

from .base import PlatformAdapter, SupportStatus, env_path


class WindowsPlatformAdapter(PlatformAdapter):
    key = "windows"
    display_name = "Windows Full Builder"
    role = "full-builder"
    support_status = "NOT TESTED"
    package_formats = ("MSIX", "MSI", "Portable ZIP", "wheel")
    notes = (
        "Windows is a planned full-builder platform; support is not claimed until Windows CI and real-machine smoke pass.",
        "PowerShell must not be used as an unrestricted execution bridge.",
    )

    def native_data_dir(self, app_name: str = "CLI UI Forge") -> Path:
        return env_path("APPDATA", Path.home() / "AppData" / "Roaming") / app_name

    def temp_dir(self) -> Path:
        return env_path("TEMP", Path.home() / "AppData" / "Local" / "Temp")

    def _capabilities(self) -> dict[str, SupportStatus]:
        return {
            "paths": "NOT TESTED",
            "application_data_directories": "NOT TESTED",
            "temporary_directories": "NOT TESTED",
            "process_creation": "NOT TESTED",
            "process_tree_cancellation": "NOT TESTED",
            "file_permissions": "NOT TESTED",
            "opening_urls": "NOT TESTED",
            "desktop_shortcuts": "NOT TESTED",
            "installer_behavior": "UNSUPPORTED",
            "secret_storage": "NOT TESTED",
            "notifications": "NOT TESTED",
            "network_discovery": "UNSUPPORTED",
            "firewall_guidance": "NOT TESTED",
            "code_signing": "NOT TESTED",
            "package_formats": "NOT TESTED",
        }
