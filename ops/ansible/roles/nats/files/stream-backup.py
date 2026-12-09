#!/usr/bin/env python3
"""Copy an encrypted snapshot of each JetStream stream to the backup bucket."""

import argparse
import json
import os
import subprocess  # nosec B404 - fixed argv commands, no shell
import sys
import tarfile
import tempfile
from datetime import UTC, datetime
from pathlib import Path

DAILY = 7
WEEKLY = 4
STAMP = "%Y%m%dT%H%M%SZ"
# Seconds any one nats, age or aws command may run before the job fails.
TIMEOUT = 3600


def run(argv: list[str]) -> str:
    try:
        done = subprocess.run(  # nosec B603
            argv, check=False, capture_output=True, text=True, timeout=TIMEOUT
        )
    except subprocess.TimeoutExpired as error:
        message = f"{Path(argv[0]).name} {argv[1]}: timed out after {TIMEOUT}s"
        raise ValueError(message) from error
    if done.returncode:
        message = f"{Path(argv[0]).name} {argv[1]}: {done.stderr.strip()}"
        raise ValueError(message)
    return done.stdout


def keep(names: list[str]) -> set[str]:
    """The newest snapshot of each of the last DAILY days and WEEKLY weeks."""
    newest: dict[tuple[str, str], str] = {}
    for name in sorted(names):
        taken = datetime.strptime(name.split(".")[0], STAMP)
        year, week, _ = taken.isocalendar()
        newest["day", taken.strftime("%Y%m%d")] = name
        newest["week", f"{year}-{week:02d}"] = name
    days = sorted(key for key in newest if key[0] == "day")[-DAILY:]
    weeks = sorted(key for key in newest if key[0] == "week")[-WEEKLY:]
    return {newest[key] for key in [*days, *weeks]}


def snapshot(nats: list[str], stream: str, recipients: Path, target: str) -> None:
    now = datetime.now(UTC).strftime(STAMP)
    prefix = f"{target}/{stream}/"
    with tempfile.TemporaryDirectory(prefix="nats-backup-") as scratch:
        backup = Path(scratch) / "backup"
        run([*nats, "backup", "stream", stream, str(backup), "--no-progress"])
        archive = Path(scratch) / "stream.tar"
        with tarfile.open(archive, "w") as tar:
            tar.add(backup, arcname=stream)
        encrypted = Path(scratch) / "stream.tar.age"
        run(["age", "-R", str(recipients), "-o", str(encrypted), str(archive)])
        run(["aws", "s3", "cp", str(encrypted), f"{prefix}{now}.tar.age"])
    # Prune only after the upload succeeded.
    listing = run(["aws", "s3", "ls", prefix]).splitlines()
    names = [line.split()[-1] for line in listing if line.endswith(".tar.age")]
    for name in sorted(set(names) - keep(names)):
        run(["aws", "s3", "rm", f"{prefix}{name}"])


def backup(args: argparse.Namespace) -> str:
    result = "pass"
    for account in args.account:
        # The backup user's context of this name holds the server and credentials.
        nats = ["nats", "--context", account]
        for stream in json.loads(run([*nats, "stream", "ls", "-j"])) or []:
            snapshot(nats, stream, args.recipients, f"{args.bucket}/{account}")
            result = "uploaded"
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account", action="append", required=True)
    parser.add_argument("--recipients", type=Path, required=True)
    parser.add_argument("--bucket", required=True, help="s3://bucket/prefix")
    parser.add_argument("--status", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        result = backup(args)
    except (OSError, ValueError) as error:
        result = f"failed: {error}"
        print(result, file=sys.stderr)
    ended = datetime.now(UTC).isoformat(timespec="seconds")
    pending = args.status.with_suffix(".pending")
    pending.write_text(json.dumps({"result": result, "ended": ended}))
    pending.replace(args.status)
    return int(result.startswith("failed"))


if __name__ == "__main__":
    raise SystemExit(main())
