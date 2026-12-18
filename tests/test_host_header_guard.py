"""Local servers must refuse requests whose Host header isn't this machine
on this port. Otherwise a web page could use DNS rebinding to read the
CSRF token and post to the server."""

from __future__ import annotations

import http.client
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast

from cli_ui_forge import server
from cli_ui_forge.generator import generate_app
from cli_ui_forge.models import Analysis, CliField
from cli_ui_forge.storage import Storage
from cli_ui_forge.studio import RepoToAppStudio

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_studio import write_sample_project


def _status(port: int, host_header: str, method: str = "GET", path: str = "/no-such-page") -> int:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.putrequest(method, path, skip_host=True)
        conn.putheader("Host", host_header)
        conn.putheader("Content-Length", "0")
        conn.endheaders()
        return conn.getresponse().status
    finally:
        conn.close()


def _assert_host_rules(case: unittest.TestCase, port: int, ok_path: str, post_path: str) -> None:
    for bad in (
        f"evil.example:{port}",
        "evil.example",
        f"127.0.0.1.evil.example:{port}",
        f"localhost:{port + 1}",
        "",
    ):
        case.assertEqual(_status(port, bad, "GET", ok_path), 421, bad)
        case.assertEqual(_status(port, bad, "POST", post_path), 421, bad)
    for good in (f"127.0.0.1:{port}", f"localhost:{port}", f"LOCALHOST:{port}"):
        case.assertNotEqual(_status(port, good, "GET", ok_path), 421, good)


def _url_port(url: str) -> int:
    return int(url.rstrip("/").rsplit(":", 1)[1])


class HostHeaderGuardTests(unittest.TestCase):
    def test_main_server_rejects_foreign_host(self) -> None:
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            _assert_host_rules(self, httpd.server_port, "/no-such-page", "/analyze")
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_generated_cli_app_rejects_foreign_host(self) -> None:
        item = Analysis(
            analysis_id="host-test",
            requested_target="demo",
            display_name="Demo CLI",
            base_command=["/usr/bin/printf"],
            working_directory=None,
            framework="argparse",
            help_text="demo help",
            fields=[CliField(name="arguments", kind="raw_args")],
        )
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "home").mkdir()
            result = generate_app(item, output_root=root / "out", install_desktop=False, home=root / "home")
            app_dir = Path(result["app_dir"])
            env = dict(os.environ, BROWSER="true")
            proc = subprocess.Popen(
                [sys.executable, str(app_dir / "app.py")],
                cwd=app_dir,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                assert proc.stdout is not None
                url = proc.stdout.readline().strip()
                self.assertTrue(url.startswith("http://127.0.0.1:"), url)
                _assert_host_rules(self, _url_port(url), "/", "/preview")
            finally:
                proc.terminate()
                proc.wait(timeout=5)

    def test_generated_studio_app_rejects_foreign_host(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = write_sample_project(root)
            storage = Storage(root / "state.sqlite3")
            project = cast(
                dict[str, Any], RepoToAppStudio(storage.path, root / "data", storage.brain()).import_source(str(source))
            )
            generated_dir = Path(str(project["generated_source_dir"]))
            proc = subprocess.Popen(
                [sys.executable, str(generated_dir / "app.py"), "--no-browser", "--port", "0"],
                cwd=generated_dir,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                assert proc.stdout is not None
                line = proc.stdout.readline().strip()
                url = line.split("Generated Studio App: ", 1)[1]
                _assert_host_rules(self, _url_port(url), "/", "/api/run")
            finally:
                proc.terminate()
                proc.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
