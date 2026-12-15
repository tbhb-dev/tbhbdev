# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Unit tests for the Apple release image version check script."""

import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

SCRIPT = Path(sys.argv[1]).resolve()
PLATFORMS = ("ios", "macos")

FAKE_DOCKER = textwrap.dedent(
    """\
    import json
    import os
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from pathlib import Path
    import signal
    import subprocess
    import sys
    import time
    import urllib.request

    state_dir = Path(os.environ["FAKE_DOCKER_DIR"])
    args = sys.argv[1:]

    if args[:1] == ["--serve"]:
        api_url = args[1]
        platform = os.environ["FAKE_PLATFORM"]
        stub_version = os.environ["FAKE_STUB_VERSION"]
        stub_api_version = os.environ.get("FAKE_STUB_API_VERSION", "")
        drop_first = os.environ.get("FAKE_DROP_FIRST") == "1"

        class Handler(BaseHTTPRequestHandler):
            attempts = 0

            def do_GET(self) -> None:
                Handler.attempts += 1
                if drop_first and Handler.attempts == 1:
                    return
                if self.path != f"/bff/{platform}/v1/version":
                    self.send_error(404)
                    return
                with urllib.request.urlopen(f"{api_url}/v1/version", timeout=3) as resp:
                    upstream = json.loads(resp.read())["version"]
                body = json.dumps(
                    {
                        "version": stub_version,
                        "apiVersion": stub_api_version or upstream,
                    }
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return

        server = HTTPServer(("127.0.0.1", 0), Handler)
        (state_dir / "pid.txt").write_text(str(os.getpid()))
        (state_dir / "port.txt").write_text(str(server.server_port))
        server.serve_forever()
    elif args[:2] == ["network", "inspect"]:
        print("127.0.0.1")
    elif args[:1] == ["run"]:
        api_url = ""
        for idx, arg in enumerate(args):
            if arg == "--env" and idx + 1 < len(args):
                key, _, value = args[idx + 1].partition("=")
                if key == "API_URL":
                    api_url = value
        subprocess.Popen(
            [sys.executable, __file__, "--serve", api_url],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        port_file = state_dir / "port.txt"
        for _ in range(100):
            if port_file.exists():
                break
            time.sleep(0.05)
        print("fake-container")
    elif args[:1] == ["port"]:
        print(f"127.0.0.1:{(state_dir / 'port.txt').read_text().strip()}")
    elif args[:1] == ["rm"]:
        pid_file = state_dir / "pid.txt"
        if pid_file.exists():
            try:
                os.kill(int(pid_file.read_text().strip()), signal.SIGTERM)
            except (ProcessLookupError, ValueError):
                pass
        with (state_dir / "docker.log").open("a") as log:
            log.write(f"rm {args[-1]}\\n")
    else:
        sys.exit(f"unexpected docker args: {args}")
    """
)


class CheckAppleReleaseTest(unittest.TestCase):
    """Verify check_apple_release.py against a stub Docker backend."""

    def run_check(
        self,
        platform: str,
        stub_version: str,
        stub_api_version: str = "",
        drop_first: bool = False,
    ) -> tuple[subprocess.CompletedProcess[str], str]:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            fake_docker = root / "fake_docker.py"
            fake_docker.write_text(FAKE_DOCKER)
            wrapper = bin_dir / "docker"
            wrapper.write_text(f'#!/bin/sh\nexec "$TEST_PYTHON" "{fake_docker}" "$@"\n')
            wrapper.chmod(0o755)

            def cleanup_server() -> None:
                pid_file = root / "pid.txt"
                if pid_file.exists():
                    try:
                        os.kill(int(pid_file.read_text().strip()), signal.SIGTERM)
                    except ProcessLookupError, ValueError:
                        pass

            self.addCleanup(cleanup_server)

            env = os.environ.copy()
            env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
            env["TEST_PYTHON"] = sys.executable
            env["FAKE_DOCKER_DIR"] = str(root)
            env["FAKE_PLATFORM"] = platform
            env["FAKE_STUB_VERSION"] = stub_version
            env["FAKE_STUB_API_VERSION"] = stub_api_version
            env["FAKE_DROP_FIRST"] = "1" if drop_first else ""

            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    f"ghcr.io/tbhb-dev/tbhbdev-bff-{platform}@sha256:test",
                    "1.2.3",
                    platform,
                ],
                env=env,
                capture_output=True,
                check=False,
                text=True,
                timeout=30,
            )
            docker_log = (
                (root / "docker.log").read_text()
                if (root / "docker.log").exists()
                else ""
            )
            return result, docker_log

    def test_matching_version_and_api_version_passes(self) -> None:
        for platform in PLATFORMS:
            with self.subTest(platform=platform):
                result, docker_log = self.run_check(platform, stub_version="1.2.3")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("1.2.3", result.stdout)
                self.assertIn("rm fake-container", docker_log)

    def test_mismatched_version_fails_and_removes_container(self) -> None:
        for platform in PLATFORMS:
            with self.subTest(platform=platform):
                result, docker_log = self.run_check(platform, stub_version="0.0.0")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("0.0.0", result.stderr)
                self.assertIn("1.2.3", result.stderr)
                self.assertIn("rm fake-container", docker_log)

    def test_mismatched_api_version_fails_and_removes_container(self) -> None:
        for platform in PLATFORMS:
            with self.subTest(platform=platform):
                result, docker_log = self.run_check(
                    platform, stub_version="1.2.3", stub_api_version="wrong-api"
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("apiVersion", result.stderr)
                self.assertIn("api-build", result.stderr)
                self.assertIn("rm fake-container", docker_log)

    def test_retries_empty_reply_during_startup(self) -> None:
        for platform in PLATFORMS:
            with self.subTest(platform=platform):
                result, docker_log = self.run_check(
                    platform, stub_version="1.2.3", drop_first=True
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("1.2.3", result.stdout)
                self.assertIn("rm fake-container", docker_log)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
