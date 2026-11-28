"""Remove stale agent Bazel output bases with standalone system Python."""

import argparse
import os
import pwd
import shutil
import stat
import sys
import time
from pathlib import Path


def _stale_base(base: Path, cutoff: float) -> os.stat_result | None:
    try:
        status = base.lstat()
        if not stat.S_ISDIR(status.st_mode) or status.st_mtime >= cutoff:
            return None
        for directory in (base / "server", base / "execroot"):
            try:
                child = directory.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISDIR(child.st_mode) and child.st_mtime >= cutoff:
                return None
    except FileNotFoundError:
        return None

    try:
        pid = int((base / "server" / "server.pid.txt").read_text())
        if pid <= 0:
            return None
        os.kill(pid, 0)
    except FileNotFoundError, NotADirectoryError, ProcessLookupError:
        return status
    except PermissionError, ValueError, OverflowError:
        # An unreadable, malformed, or inaccessible PID cannot prove inactivity.
        return None
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user", default="agent")
    parser.add_argument("--max-age-days", type=int, default=3)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)
    if args.max_age_days < 0:
        parser.error("--max-age-days must be nonnegative")
    try:
        home = Path(pwd.getpwnam(args.user).pw_dir)
    except KeyError:
        parser.error(f"unknown user {args.user!r}")
    anchor, cache = (
        (Path("/private/var"), "tmp")
        if sys.platform == "darwin"
        else (
            home,
            ".cache/bazel",
        )
    )
    root = anchor / cache / f"_bazel_{args.user}"
    cutoff = time.time() - args.max_age_days * 86400
    candidates = total_bytes = removed = failed = 0

    try:
        if root.resolve() != anchor.resolve() / root.relative_to(anchor):
            msg = "Bazel output user root is reached through a symlink"
            raise OSError(msg)
        bases = sorted(root.iterdir())
    except FileNotFoundError:
        bases = []
    except OSError as error:
        print(f"bazel-output-base-reaper: failed to scan {root}: {error}")
        bases = []
        failed += 1

    for base in bases:
        if base.name in {"install", "cache"}:
            continue
        try:
            original = _stale_base(base, cutoff)
        except OSError as error:
            print(f"bazel-output-base-reaper: failed to inspect {base}: {error}")
            failed += 1
            continue
        if original is None:
            continue
        candidates += 1
        size = 0
        action = "would remove"
        detail = ""
        try:
            walk_errors: list[OSError] = []
            for _, _, files, directory_fd in os.fwalk(base, onerror=walk_errors.append):
                for name in files:
                    status = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
                    if stat.S_ISREG(status.st_mode):
                        size += status.st_size
                if args.live:
                    mode = stat.S_IMODE(os.fstat(directory_fd).st_mode)
                    if not mode & stat.S_IWUSR:
                        os.fchmod(directory_fd, mode | stat.S_IWUSR)
            if walk_errors:
                raise walk_errors[0]
            if args.live:
                current = _stale_base(base, cutoff)
                if current is None or not os.path.samestat(original, current):
                    action = "kept"
                else:
                    shutil.rmtree(base)
                    removed += 1
                    action = "removed"
        except OSError as error:
            failed += 1
            action = "failed"
            detail = f" ({error})"
        total_bytes += size
        print(f"bazel-output-base-reaper: {action} {base} bytes={size}{detail}")

    print(
        f"bazel-output-base-reaper: candidates={candidates} bytes={total_bytes} "
        f"removed={removed} failed={failed}"
    )
    return int(failed > 0)


if __name__ == "__main__":
    sys.exit(main())
