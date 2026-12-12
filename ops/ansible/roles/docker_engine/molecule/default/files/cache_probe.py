# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Serve a tiny image at each cache API path and verify the clients use it."""

import hashlib
import json
import ssl
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import urlsplit

UPSTREAMS = {
    "docker.io": "dockerhub",
    "ghcr.io": "ghcr",
    "quay.io": "quay",
    "gcr.io": "gcr",
}
REPO = "library/registry-cache-probe"
REQUESTS = []
OBJECTS = {}


def publish(path, media_type, value):
    content = json.dumps(value).encode()
    digest = "sha256:" + hashlib.sha256(content).hexdigest()
    OBJECTS[f"{path}/{digest}"] = (content, media_type, digest)
    return {"digest": digest, "mediaType": media_type, "size": len(content)}


class Registry(BaseHTTPRequestHandler):
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = urlsplit(self.path).path
        REQUESTS.append(path)
        if path.endswith("/v2/"):
            self.send_response(200)
            self.send_header("Docker-Distribution-Api-Version", "registry/2.0")
            self.end_headers()
            return
        if path not in OBJECTS:
            self.send_error(404)
            return
        content, media_type, digest = OBJECTS[path]
        self.send_response(200)
        self.send_header("Content-Type", media_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Docker-Content-Digest", digest)
        self.end_headers()
        if self.command == "GET":
            self.wfile.write(content)


with (
    TemporaryDirectory() as temporary,
    ThreadingHTTPServer(("127.0.0.1", 18090), Registry) as server,
):
    pem = Path(temporary) / "registry.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=127.0.0.1",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            pem,
            "-out",
            pem,
        ],
        check=True,
        capture_output=True,
    )
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(pem)
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    Thread(target=server.serve_forever, daemon=True).start()
    for upstream, prefix in UPSTREAMS.items():
        path = f"/v2/cache/{prefix}/{REPO}"
        config = publish(
            path + "/blobs",
            "application/vnd.docker.container.image.v1+json",
            {
                "os": "linux",
                "architecture": sys.argv[2],
                "rootfs": {"type": "layers", "diff_ids": []},
                "config": {"Labels": {"cache": prefix}},
            },
        )
        manifest_type = "application/vnd.docker.distribution.manifest.v2+json"
        manifest = publish(
            path + "/manifests",
            manifest_type,
            {
                "schemaVersion": 2,
                "mediaType": manifest_type,
                "config": config,
                "layers": [],
            },
        )
        ref = f"{upstream}/{REPO}@{manifest['digest']}"
        subprocess.run(
            [
                "ctr",
                "images",
                "pull",
                "--local",
                "--skip-verify",
                "--hosts-dir",
                "/etc/containerd/certs.d",
                ref,
            ],
            check=True,
            timeout=20,
        )
        if f"{path}/manifests/{manifest['digest']}" not in REQUESTS:
            raise SystemExit(f"{upstream} did not use {path}")
        if upstream == "docker.io":
            docker_hub = ref

    REQUESTS.clear()
    subprocess.run(
        [
            "docker",
            "pull",
            docker_hub.replace("docker.io/", "127.0.0.1:18090/cache/dockerhub/", 1),
        ],
        check=True,
        timeout=20,
    )
    REQUESTS.clear()
    pull = subprocess.run(["docker", "pull", docker_hub], check=False, timeout=35)
    accepts_prefix = any(
        path.startswith(f"/v2/cache/dockerhub/{REPO}/manifests/") for path in REQUESTS
    )
    print(
        f"Docker Hub mirror accepts cache prefix: {accepts_prefix}. Paths: {REQUESTS}"
    )
    if (pull.returncode == 0) != accepts_prefix:
        raise SystemExit("Docker Hub mirror request and pull result disagree")
    if not REQUESTS or accepts_prefix != (sys.argv[1] == "yes"):
        raise SystemExit("Docker Hub mirror probe disagrees with the role default")
