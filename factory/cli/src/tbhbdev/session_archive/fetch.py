# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""`tbhbdev session-archive fetch`: copy each ended run's session files."""

import argparse
import hashlib
import json
import re
import stat
import sys
from pathlib import Path

from tbhbdev.agent import runfiles
from tbhbdev.agent.decisions import runfiles_names
from tbhbdev.agent.model import NAME
from tbhbdev.session_archive import keep, upload

_ID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
# Only a file named like a session is taken, so credentials and settings that
# sit beside one never are.
_FILES = {
    "codex": re.compile(rf"rollout-.+-(?P<id>{_ID})\.jsonl(?:\.zst)?"),
    "claude": re.compile(rf"(?P<id>{_ID})\.jsonl"),
}


def _directory(harness: str, entry: dict[str, object], state: Path, home: Path) -> Path:
    if harness == "codex":
        return state / "tbhbdev" / "sessions" / "kept" / str(entry["run"]) / "codex"
    # Claude names a project directory for the working directory it ran in.
    worktree = re.sub(r"[^A-Za-z0-9]", "-", str(entry.get("worktree")))
    return home / ".claude" / "projects" / worktree


def _sessions(harness: str, directory: Path) -> dict[Path, str]:
    """The regular files in DIRECTORY that are sessions, with their ids.

    A link, or a directory that is one, is never followed.
    """
    if directory.is_symlink() or not directory.is_dir():
        return {}
    return {
        path: matched["id"]
        for path in sorted(directory.iterdir())
        if (matched := _FILES[harness].fullmatch(path.name))
        and stat.S_ISREG(path.lstat().st_mode)
    }


def _archive(entry: dict[str, object], state: Path, home: Path) -> bool:
    """Copy one ended run's files and write its manifest; False if none."""
    run, harness = str(entry["run"]), str(entry["harness"])
    destination = state / "tbhbdev" / "sessions" / "raw" / run
    manifest: dict[str, object] = {
        "run": run,
        "harness": harness,
        "status": "unsupported",
        "session_ids": [],
        "files": [],
    }
    if harness != "agy":
        sessions = _sessions(harness, _directory(harness, entry, state, home))
        if not sessions:
            return False
        files = []
        for source in sessions:
            keep.copy_file(source, destination)
            data = (destination / source.name).read_bytes()
            files.append(
                {
                    "name": source.name,
                    "size": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
            )
        ids = sorted(set(sessions.values()))
        manifest |= {"status": "copied", "session_ids": ids, "files": files}
    for directory in (destination.parent, destination):
        runfiles.private_dir(directory)
    text = json.dumps(manifest, indent=2) + "\n"
    runfiles.atomic(destination / "manifest.json", text)
    return True


def fetch(home: Path) -> int:
    """Archive every ended run without a manifest; 1 if any copy failed."""
    state = runfiles.state_home(home)
    runs = state / runfiles_names.DIRECTORY
    if not runs.is_dir():
        return 0
    failed = 0
    for run, entry in sorted(runfiles.latest(runs).items()):
        if (
            entry.get("state") != "ended"
            or not NAME.fullmatch(run)
            or entry.get("harness") not in {"codex", "claude", "agy"}
            or (state / "tbhbdev/sessions/raw" / run / "manifest.json").exists()
        ):
            continue
        try:
            if not _archive(entry, state, home):
                sys.stderr.write(f"session-archive: {run}: no session files yet\n")
        except OSError as error:
            failed += 1
            sys.stderr.write(f"session-archive: {run}: {type(error).__name__}\n")
    return int(failed > 0)


def main(argv: list[str], prog: str) -> int:
    parser = argparse.ArgumentParser(prog=prog, description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("fetch", help="copy ended runs' session files into the raw archive")
    up = sub.add_parser(
        "upload", help="copy fetched session sets to the sessions bucket"
    )
    up.add_argument("--endpoint", default="", help="S3 endpoint URL")
    up.add_argument("--bucket", default="sessions", help="target S3 bucket name")
    up.add_argument("--region", default="us-east-1", help="S3 signing region")
    up.add_argument(
        "--credentials-file",
        default="",
        help="JSON file with access_key and secret_key",
    )
    up.add_argument(
        "--loki-url",
        default="",
        help="Loki base URL (defaults to TBHBDEV_LOKI_URL)",
    )
    ns = parser.parse_args(argv)
    if ns.command == "upload":
        creds = Path(ns.credentials_file) if ns.credentials_file else None
        return upload.run(
            Path.home(),
            upload.Config(
                endpoint=ns.endpoint,
                bucket=ns.bucket,
                region=ns.region,
                credentials_file=creds,
                loki_url=ns.loki_url,
            ),
        )
    return fetch(Path.home())
