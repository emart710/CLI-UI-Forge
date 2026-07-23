from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Any, cast

from cli_ui_forge.platforms import current_platform_report, platform_manifest_for_schema
from cli_ui_forge.platforms.manifest import validate_platform_capability_manifest


class PlatformFoundationTests(unittest.TestCase):
    def test_current_platform_report_is_honest_and_complete(self) -> None:
        report = current_platform_report(Path("/tmp/cli-ui-forge-test-data"))

        self.assertIn(report["support_status"], {"PARTIALLY SUPPORTED", "NOT TESTED"})
        self.assertEqual(report["loopback_default"], True)
        self.assertEqual(report["lan_binding_default"], False)
        capabilities = cast(dict[str, Any], report["capabilities"])
        self.assertIn("process_creation", capabilities)
        self.assertIn("package_formats", capabilities)
        if sys.platform == "darwin":
            self.assertEqual(report["platform_key"], "macos")
        elif sys.platform.startswith("linux"):
            self.assertEqual(report["platform_key"], "linux")

    def test_platform_manifest_routes_heavy_apps_to_full_builder_or_companion(self) -> None:
        manifest = platform_manifest_for_schema(
            {
                "schema_version": "1.0",
                "project_id": "demo",
                "commands": [
                    {
                        "id": "run",
                        "name": "Run",
                        "base_command": ["python3", "app.py"],
                        "long_running": True,
                    }
                ],
                "permissions": ["repository_scan"],
            }
        )

        self.assertTrue(manifest["requires"]["subprocess"])
        self.assertTrue(manifest["requires"]["repository_scan"])
        self.assertTrue(manifest["requires"]["long_running_process"])
        self.assertEqual(manifest["targets"]["macos"], "full-local")
        self.assertEqual(manifest["targets"]["windows"], "full-local")
        self.assertEqual(manifest["targets"]["linux"], "full-local")
        self.assertEqual(manifest["targets"]["ios"], "companion-hosted")
        self.assertEqual(manifest["targets"]["ipados"], "companion-hosted")
        self.assertEqual(manifest["targets"]["android"], "companion-hosted")
        self.assertEqual(manifest["targets"]["android_local_lite"], "unsupported")
        self.assertIn("full-builder", " ".join(manifest["reasons"]["ios"]))
        self.assertEqual(validate_platform_capability_manifest(manifest), manifest)

    def test_platform_manifest_rejects_unsupported_targets_and_elevated_privilege(self) -> None:
        unsupported = platform_manifest_for_schema(
            {
                "schema_version": "1.0",
                "project_id": "danger",
                "commands": [{"id": "install", "name": "Install"}],
                "permissions": ["elevated_privileges"],
            }
        )
        self.assertTrue(unsupported["requires"]["elevated_privileges"])
        self.assertTrue(all(target == "unsupported" for target in unsupported["targets"].values()))

        bad = dict(unsupported)
        bad["targets"] = {**unsupported["targets"], "ios": "full-local"}
        with self.assertRaises(ValueError):
            validate_platform_capability_manifest(bad)


if __name__ == "__main__":
    unittest.main()
