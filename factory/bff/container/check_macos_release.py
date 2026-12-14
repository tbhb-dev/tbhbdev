# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Check the build version served by a digest-pinned macOS backend image."""

import json
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread


class UpstreamVersion(BaseHTTPRequestHandler):
    """Serve the upstream API version required by the backend."""

    def do_GET(self) -> None:
        if self.path != "/v1/version":
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"version":"api-build"}')


image, expected = sys.argv[1:]
# Bind the upstream fixture to the Docker bridge so the container can reach it.
gateway = subprocess.check_output(
    [
        "docker",
        "network",
        "inspect",
        "bridge",
        "--format",
        "{{(index .IPAM.Config 0).Gateway}}",
    ],
    text=True,
).strip()
with ThreadingHTTPServer((gateway, 0), UpstreamVersion) as upstream:
    Thread(target=upstream.serve_forever, daemon=True).start()
    try:
        container = subprocess.check_output(
            [
                "docker",
                "run",
                "--detach",
                "--publish",
                "127.0.0.1::8080",
                "--env",
                f"API_URL=http://{gateway}:{upstream.server_port}",
                image,
            ],
            text=True,
        ).strip()
        try:
            address = subprocess.check_output(
                ["docker", "port", container, "8080/tcp"], text=True
            ).strip()
            response = subprocess.check_output(
                [
                    "curl",
                    "--fail",
                    "--silent",
                    "--show-error",
                    "--retry",
                    "5",
                    "--retry-connrefused",
                    "--max-time",
                    "5",
                    f"http://{address}/bff/macos/v1/version",
                ]
            )
            version = json.loads(response).get("version")
            if version != expected:
                sys.exit(
                    f"macOS backend returned version {version!r}, expected {expected!r}"
                )
            print(f"Verified macOS backend version {version} from {image}")
        finally:
            subprocess.run(["docker", "rm", "--force", container], check=True)
    finally:
        upstream.shutdown()
