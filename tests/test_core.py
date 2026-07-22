from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from cli_ui_forge.analyzer import classify_target
from cli_ui_forge.generator import generate_app
from cli_ui_forge.help_parser import parse_help
from cli_ui_forge.models import Analysis, CliField
from cli_ui_forge.safety import redact_sensitive
from cli_ui_forge.storage import Storage
from cli_ui_forge.util import slugify


class CoreTests(unittest.TestCase):
    def test_slugify(self) -> None:
        self.assertEqual(slugify("My Great CLI!"), "my-great-cli")

    def test_help_parser(self) -> None:
        text = """usage: demo [-h] --name NAME [--count COUNT] [--excited]\n\noptions:\n  -h, --help       show this help message and exit\n  --name NAME      Name to greet (required)\n  --count COUNT    Number of greetings (default: 1)\n  --excited        Add excitement\n"""
        fields = parse_help(text)
        by_name = {field.name: field for field in fields}
        self.assertIn("name", by_name)
        self.assertTrue(by_name["name"].required)
        self.assertEqual(by_name["excited"].kind, "boolean")
        self.assertIn("arguments", by_name)

    def test_generate_app(self) -> None:
        item = Analysis(
            analysis_id="test",
            requested_target="demo",
            display_name="Demo CLI",
            base_command=["/usr/bin/printf"],
            working_directory=None,
            framework="argparse",
            help_text="demo help",
            fields=[CliField(name="arguments", kind="raw_args")],
            warnings=["test warning"],
        )
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fake_home = root / "home"
            (fake_home / "Desktop").mkdir(parents=True)
            result = generate_app(item, output_root=root / "out", install_desktop=True, home=fake_home)
            app_dir = Path(result["app_dir"])
            self.assertTrue((app_dir / "app.py").is_file())
            self.assertTrue((app_dir / "launch.sh").is_file())
            schema = json.loads((app_dir / "schema.json").read_text("utf-8"))
            self.assertEqual(schema["display_name"], "Demo CLI")
            self.assertTrue(Path(result["desktop_entry"]).is_file())
            self.assertTrue(Path(result["desktop_copy"]).is_file())

    def test_classify_target_input(self) -> None:
        self.assertEqual(classify_target("nmap"), "installed-command")
        self.assertEqual(classify_target("git clone"), "command-with-subcommand")
        self.assertEqual(classify_target("/tmp/demo.py"), "python-script")
        self.assertEqual(classify_target("https://github.com/example/example-cli"), "remote-git-repository")

    def test_redact_sensitive_text(self) -> None:
        text = "token=abc123 and password=secret"
        redacted = redact_sensitive(text)
        self.assertIn("[REDACTED]", redacted)
        self.assertNotIn("secret", redacted)

    def test_storage_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            storage = Storage(Path(temp) / "state.sqlite3")
            storage.record_analysis({"analysis_id": "abc", "display_name": "Demo"})
            storage.record_generation({"analysis_id": "abc", "app_id": "demo-gui"})
            rows = storage.list_generations()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["app_id"], "demo-gui")


if __name__ == "__main__":
    unittest.main()
