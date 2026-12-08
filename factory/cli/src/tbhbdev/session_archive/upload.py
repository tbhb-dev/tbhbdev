# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""`tbhbdev session-archive upload`: copy fetched session sets to S3."""

import hashlib
import hmac
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx2

from tbhbdev.support.base_dirs import load_base_dirs

GUARD_KEY = "_guard/repeat-put-probe"
LOKI_URL_ENV = "TBHBDEV_LOKI_URL"
TIMEOUT = httpx2.Timeout(10.0, connect=5.0)
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_SESSION_FILE = re.compile(rf"(?:rollout-.+-)?(?P<id>{_UUID})\.jsonl(?:\.zst)?")


class _UploadError(Exception):
    """Raised when an S3 or Loki request fails."""


@dataclass(frozen=True)
class Config:
    """Target bucket and endpoint settings for an upload pass."""

    endpoint: str
    bucket: str = "sessions"
    region: str = "us-east-1"
    credentials_file: Path | None = None
    loki_url: str = ""


def _client() -> httpx2.Client:
    return httpx2.Client(timeout=TIMEOUT)


def _hash_id(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def _sign(
    url: httpx2.URL,
    body_hash: str,
    headers: dict[str, str],
    creds: tuple[str, str],
    region: str,
) -> dict[str, str]:
    now = datetime.now(UTC)
    amz_date, stamp = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    signed = {
        **headers,
        "host": url.netloc.decode("ascii"),
        "x-amz-content-sha256": body_hash,
        "x-amz-date": amz_date,
    }
    keys = sorted(k.lower() for k in signed)
    lower = {k.lower(): v.strip() for k, v in signed.items()}
    canon_hdrs = "".join(f"{k}:{lower[k]}\n" for k in keys)
    canon_req = "\n".join(
        ["PUT", url.path or "/", "", canon_hdrs, ";".join(keys), body_hash]
    )
    scope = f"{stamp}/{region}/s3/aws4_request"
    sts = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            scope,
            hashlib.sha256(canon_req.encode()).hexdigest(),
        ]
    )
    k = _hmac(
        _hmac(_hmac(_hmac(f"AWS4{creds[1]}".encode(), stamp), region), "s3"),
        "aws4_request",
    )
    sig = hmac.new(k, sts.encode(), hashlib.sha256).hexdigest()
    signed["Authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={creds[0]}/{scope}, "
        f"SignedHeaders={';'.join(keys)}, Signature={sig}"
    )
    return signed


def _put_create_only(
    client: httpx2.Client,
    config: Config,
    creds: tuple[str, str] | None,
    key: str,
    body: bytes,
) -> str:
    url = httpx2.URL(f"{config.endpoint.rstrip('/')}/{config.bucket}/{key}")
    headers = {"If-None-Match": "*"}
    if creds is not None:
        headers = _sign(
            url, hashlib.sha256(body).hexdigest(), headers, creds, config.region
        )
    resp = client.put(url, content=body, headers=headers)
    if resp.status_code in {200, 201, 204}:
        return "created"
    if resp.status_code == httpx2.codes.PRECONDITION_FAILED:
        return "refused_repeat"
    message = f"unexpected status {resp.status_code} for {key}"
    raise _UploadError(message)


def _guard_met(
    client: httpx2.Client, config: Config, creds: tuple[str, str] | None
) -> bool:
    try:
        first = _put_create_only(client, config, creds, GUARD_KEY, b"probe\n")
        if first == "refused_repeat":
            return True
        second = _put_create_only(client, config, creds, GUARD_KEY, b"probe\n")
    except httpx2.HTTPError, _UploadError:
        return False
    return second == "refused_repeat"


def _session_id_for(filename: str, fallback: list[str]) -> str:
    if (matched := _SESSION_FILE.fullmatch(filename)) is not None:
        return matched["id"]
    if len(fallback) == 1:
        return fallback[0]
    message = f"cannot determine session id for {filename}"
    raise _UploadError(message)


def _send_loki(client: httpx2.Client, loki_url: str, entry: dict[str, object]) -> None:
    if not loki_url:
        return
    resp = client.post(
        f"{loki_url.rstrip('/')}/loki/api/v1/push",
        json={
            "streams": [
                {
                    "stream": {"job": "session-archive"},
                    "values": [[str(time.time_ns()), json.dumps(entry)]],
                }
            ]
        },
    )
    resp.raise_for_status()


def _upload_run(
    client: httpx2.Client,
    config: Config,
    creds: tuple[str, str] | None,
    run_dir: Path,
    loki_url: str,
) -> None:
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    files = manifest.get("files") or []
    if manifest.get("status") != "copied" or not files:
        return
    run_name, harness = str(manifest["run"]), str(manifest["harness"])
    launch_hash = _hash_id(run_name)
    session_ids = [str(s) for s in manifest.get("session_ids", [])]
    counts = {"created": 0, "refused_repeat": 0}
    keys: list[str] = []
    by_session: dict[str, list[dict[str, object]]] = {}

    # 1. Write session objects first.
    for item in files:
        name = str(item["name"])
        s_hash = _hash_id(_session_id_for(name, session_ids))
        suffix = "".join(Path(name).suffixes)
        key = f"{harness}/{s_hash}/{str(item['sha256'])[:16]}{suffix}"
        counts[
            _put_create_only(client, config, creds, key, (run_dir / name).read_bytes())
        ] += 1
        keys.append(key)
        entry = {
            "name": name,
            "key": key,
            "size": item["size"],
            "sha256": item["sha256"],
        }
        by_session.setdefault(s_hash, []).append(entry)

    # 2. Write session index objects.
    for s_hash, s_files in sorted(by_session.items()):
        key = f"index/session/{harness}/{s_hash}.json"
        body = json.dumps(
            {
                "harness": harness,
                "session_hash": s_hash,
                "run": run_name,
                "launch_hash": launch_hash,
                "files": s_files,
            }
        ).encode()
        counts[_put_create_only(client, config, creds, key, body)] += 1
        keys.append(key)

    # 3. Write launch index object last.
    launch_key = f"index/launch/{launch_hash}.json"
    launch_body = json.dumps(
        {
            "run": run_name,
            "launch_hash": launch_hash,
            "harness": harness,
            "session_hashes": sorted(by_session),
            "files": [e for items in by_session.values() for e in items],
        }
    ).encode()
    counts[_put_create_only(client, config, creds, launch_key, launch_body)] += 1
    keys.append(launch_key)

    _send_loki(
        client,
        loki_url,
        {
            "event": "session_archive_upload",
            "run": run_name,
            "harness": harness,
            "created": counts["created"],
            "refused_repeat": counts["refused_repeat"],
            "stored": counts["created"] + counts["refused_repeat"],
            "keys": keys,
        },
    )


def run(home: Path, config: Config) -> int:
    """Upload fetched session sets; 1 if guard unmet or upload fails."""
    if not config.endpoint:
        sys.stderr.write("session-archive: S3 endpoint is not configured\n")
        return 1
    loki_url = config.loki_url or os.environ.get(LOKI_URL_ENV, "")
    creds: tuple[str, str] | None = None
    if config.credentials_file is not None:
        try:
            data = json.loads(config.credentials_file.read_text(encoding="utf-8"))
            creds = (str(data["access_key"]), str(data["secret_key"]))
        except (OSError, ValueError, KeyError) as error:
            sys.stderr.write(f"session-archive: credentials: {type(error).__name__}\n")
            return 1

    raw = load_base_dirs(home=home).state_home / "tbhbdev" / "sessions" / "raw"
    with _client() as client:
        if not _guard_met(client, config, creds):
            sys.stderr.write("session-archive: S3 repeat-put guard unmet\n")
            return 1
        if not raw.is_dir():
            return 0
        failed = 0
        for run_dir in sorted(raw.iterdir()):
            if not (run_dir / "manifest.json").is_file():
                continue
            try:
                _upload_run(client, config, creds, run_dir, loki_url)
            except (
                OSError,
                ValueError,
                KeyError,
                httpx2.HTTPError,
                _UploadError,
            ) as error:
                failed += 1
                sys.stderr.write(
                    f"session-archive: {run_dir.name}: {type(error).__name__}\n"
                )
        return int(failed > 0)
