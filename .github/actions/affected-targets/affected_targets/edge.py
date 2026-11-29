# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Git, process, download, and finish primitives for affected Bazel targets."""

import errno
import hashlib
import os
import platform
import re
import secrets
import signal
import subprocess
import tempfile
import time
import urllib.request
from collections import deque
from pathlib import Path

from affected_targets import decide

TD_VERSION = "v0.34.1"
_AMD64 = "7f3360cf38d43d4d106440e8ce9d394d4b16bde52af11cd010e897394cec439b"
_ARM64 = "55d362d87b1c8d946b50ccc483d32ef48620ad1dd95eebd14e2ad41baf1baa2c"
TD_RELEASES = {
    ("Linux", "x86_64"): ("amd64", _AMD64),
    ("Linux", "aarch64"): ("arm64", _ARM64),
}
TD_URL = "https://github.com/bazel-contrib/target-determinator/releases/download/{}/{}"
STRIPPED_ENV = tuple(
    f"GITHUB_{name}" for name in ("OUTPUT", "STEP_SUMMARY", "ENV", "PATH", "STATE")
)


class FatalError(Exception):
    """Unrecoverable error that fails the selection step."""


def download(
    dest, *, opener=urllib.request.urlopen, system=None, machine=None, retries=3
):
    info = TD_RELEASES.get((system or platform.system(), machine or platform.machine()))
    if not info:
        return None
    arch, expected = info
    url = TD_URL.format(TD_VERSION, f"target-determinator.linux.{arch}")
    target = Path(dest)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    part = target.with_name(target.name + ".part")
    for _ in range(retries + 1):
        try:
            digest = hashlib.sha256()
            with opener(url, timeout=60) as resp, part.open("wb") as handle:
                while chunk := resp.read(65536):
                    digest.update(chunk)
                    handle.write(chunk)
        except OSError:
            part.unlink(missing_ok=True)
            continue
        if digest.hexdigest() != expected:
            part.unlink(missing_ok=True)
            return None
        part.chmod(0o755)
        part.replace(target)
        return target
    return None


def stripped_env(env):
    return {key: value for key, value in env.items() if key not in STRIPPED_ENV}


def show(message, stream):
    stream.write(decide.stopped(message, secrets.token_hex(16)))
    stream.flush()


def _killpg(pid, sig):
    try:
        os.killpg(pid, sig)
    except ProcessLookupError:
        return False
    return True


def deadline(
    cmd, seconds, *, grace=60.0, reap_polls=50, stdout=subprocess.PIPE, **popen_kw
):
    if seconds <= 0:
        return 124, b""
    proc = subprocess.Popen(
        cmd, stdin=subprocess.DEVNULL, stdout=stdout, start_new_session=True, **popen_kw
    )
    expired, out = False, b""
    try:
        try:
            out, _ = proc.communicate(timeout=seconds)
        except subprocess.TimeoutExpired:
            expired = True
            _killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                _killpg(proc.pid, signal.SIGKILL)
                proc.wait()
    finally:
        _killpg(proc.pid, signal.SIGKILL)
        for _ in range(reap_polls):
            if not _killpg(proc.pid, 0):
                break
            time.sleep(0.1)
        if proc.stdout is not None:
            proc.stdout.close()
    if expired:
        return 124, b""
    rc = proc.returncode
    return (128 - rc if rc < 0 else rc), out or b""


def git(*args, cwd, env=None, stderr=subprocess.DEVNULL):
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=stderr,
        check=False,
    )


def clean(cwd, env):
    st = git(
        "status",
        "--porcelain",
        "--untracked-files=all",
        "--ignore-submodules=none",
        cwd=cwd,
        env=env,
    )
    if st.returncode or st.stdout:
        return False
    ls = git("ls-files", "-v", "--recurse-submodules", ":/", cwd=cwd, env=env)
    if ls.returncode:
        return False
    return not any(
        line[:1] == "S" or "a" <= line[:1] <= "z"
        for line in os.fsdecode(ls.stdout).splitlines()
    )


def at_head(want, *, ran, cwd, env):
    res = git("rev-parse", "HEAD", cwd=cwd, env=env)
    if res.returncode or os.fsdecode(res.stdout).rstrip("\n") != want:
        return False
    return clean(cwd, env) if ran else True


def ensure_head(want, *, ran, cwd, env, stderr):
    if at_head(want, ran=ran, cwd=cwd, env=env):
        return True
    stderr.write(f"affected-targets: checking out the event's head {want}\n")
    stderr.flush()
    cmds = [["checkout", "-q", *(["-f"] if ran else []), "--detach", want]]
    if ran:
        cmds.append(["submodule", "update", "-q", "--recursive", "--force"])
    for args in cmds:
        res = git(*args, cwd=cwd, env=env, stderr=subprocess.STDOUT)
        show(res.stdout.decode("utf-8", "replace"), stderr)
        if res.returncode:
            return False
    return at_head(want, ran=ran, cwd=cwd, env=env)


def finish(mode, reason, want, target_file, *, ran, cwd, env, stdout, stderr):
    if mode != "all" and not at_head(want, ran=ran, cwd=cwd, env=env):
        mode, reason = "all", "the checkout changed while the tools ran"
    reason = decide.safe_reason(reason)
    if not ensure_head(want, ran=ran, cwd=cwd, env=env, stderr=stderr):
        msg = f"can't restore a clean checkout of the event's head {want}"
        raise FatalError(msg)
    if mode == "all":
        targets, count = decide.fallback(), "all"
        target_file.write_text(targets, encoding="utf-8")
    else:
        selected = [
            line
            for line in target_file.read_text(encoding="utf-8").splitlines()
            if line
        ]
        targets, count = decide.lines(selected), str(len(selected))
    delim = f"EOF_{secrets.token_hex(16)}"
    with Path(env["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as handle:
        handle.write(decide.output_text(count, reason, target_file, targets, delim))
    if summary := env.get("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a", encoding="utf-8") as handle:
            handle.write(decide.summary_text(count, reason))
    show(f"affected-targets: {count}: {reason}", stdout)


class StepFailed(Exception):
    """A tool step failed or produced unusable output."""


def select(cwd, env, target_file, head, stderr):
    base = env.get("BASE_SHA", "")
    hint = "is missing from the checkout (check out with fetch-depth: 0)"
    if env.get("EVENT") == "workflow_dispatch":
        ref = base or "HEAD^"
        verify = ("rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
        commit = git(*verify, cwd=cwd, env=env)
        if commit.returncode:
            return "all", f"the dispatch base '{ref}' {hint}", False
        base = os.fsdecode(commit.stdout).rstrip("\n")
    if git("cat-file", "-e", f"{base}^{{commit}}", cwd=cwd, env=env).returncode:
        return "all", f"the base '{base}' {hint}", False

    changed = target_file.with_name("changed")
    cmd = ("-c", "core.quotePath=false", "diff", "-z", "--raw", "--no-renames")
    args = ("--no-relative", "--ignore-submodules=none", f"--output={changed}")
    diff = git(*cmd, *args, base, head, cwd=cwd, env=env, stderr=subprocess.STDOUT)
    show(diff.stdout.decode("utf-8", "replace"), stderr)
    if diff.returncode:
        return "all", "git diff failed", False
    reason, checks = decide.classify(os.fsdecode(changed.read_bytes()))
    if reason:
        return "all", reason, False

    td = env.get("TD")
    if td is None:
        td = download(target_file.with_name("target-determinator"))
    if not td:
        return "all", "target-determinator is unavailable on this runner", False
    minutes = env.get("TIMEOUT_MINUTES") or "15"
    if not re.fullmatch(r"[1-9][0-9]*", minutes):
        return "all", f"timeout-minutes '{minutes}' is not a whole number", False
    seconds = int(env.get("TIMEOUT_SECONDS") or int(minutes) * 60)
    if not clean(cwd, env):
        reason = "has changes or flagged index entries, or git failed"
        return "all", f"the checkout of {head} {reason}", False

    opts = re.findall(r"[^ \t]+", env.get("BAZEL_OPTS", ""))
    opts.append("--skip_incompatible_explicit_targets")
    isolated = stripped_env(env)
    expires = time.monotonic() + seconds
    log_path = target_file.with_name("target-determinator.log")
    with log_path.open("a+b", buffering=0) as log:

        def run(step, *cmd, directory=cwd):
            # Capturing to a file lets the leader exit even if a child keeps stdout.
            with tempfile.TemporaryFile() as output:
                left = expires - time.monotonic()
                try:
                    status, _ = deadline(
                        cmd,
                        left,
                        cwd=directory,
                        env=isolated,
                        stdout=output,
                        stderr=log,
                    )
                except OSError as error:
                    log.write(os.fsencode(f"{error}\n"))
                    status = {errno.ENOENT: 127}.get(error.errno, 126)
                if status:
                    raise StepFailed(step, status)
                output.seek(0)
                return output.read()

        def candidates(step, directory, *flags):
            cmd = ("bazelisk", *flags, "query")
            scope = f"kind('.*_test rule|test_suite rule', {decide.SCOPE})"
            manual_query = f"attr(tags, '{decide.MANUAL}', {scope})"
            args = (*cmd, "--output=streamed_jsonproto", manual_query)
            raw = run(step, *args, directory=directory)
            try:
                manual = decide.manual_labels(raw.decode())
            except (ValueError, KeyError, TypeError) as error:
                log.write(os.fsencode(f"{error}\n"))
                raise StepFailed(step, 1) from error
            expr = decide.candidate_query(manual, env.get("QUERY", ""))
            args = (*cmd, "--strict_test_suite", "--output=label", expr)
            return run(step, *args, directory=directory)

        try:
            affected = set()
            selection_reason = "no candidate tests in common between base and head"
            selected = candidates("the query of candidate tests", cwd)
            if selected:
                prefix = git("rev-parse", "--show-prefix", cwd=cwd, env=env, stderr=log)
                if prefix.returncode:
                    raise StepFailed("locating the Bazel workspace", prefix.returncode)
                worktree = target_file.with_name("base")
                added = False
                try:
                    cmd = ("git", "worktree", "add", "--quiet", "--detach")
                    run("creating the base worktree", *cmd, worktree, base)
                    added = True
                    directory = worktree / os.fsdecode(prefix.stdout).removesuffix("\n")
                    before = candidates(
                        "the query of base candidate tests", directory, "--batch"
                    )
                finally:
                    cmd = ("worktree", "remove", "--force", str(worktree))
                    removed = git(*cmd, cwd=cwd, env=isolated, stderr=log)
                    if removed.returncode and (added or worktree.exists()):
                        raise StepFailed("removing the base worktree", 1)
                # A test newly runnable at the head joins the selection itself.
                head_tests = set(os.fsdecode(selected).splitlines())
                base_tests = set(os.fsdecode(before).splitlines())
                affected = head_tests - base_tests
                # The determinator queries the same labels at both revisions.
                common_tests = head_tests & base_tests
                if common_tests:
                    flags = ["-verbose", "-bazel", "bazelisk", "-nocache_results"]
                    flags += [
                        "-delete-cached-worktree",
                        "-before-query-error-behavior=fatal",
                    ]
                    targets = decide.label_set(sorted(common_tests, key=os.fsencode))
                    td_opts = [f"-bazel-opts={opt}" for opt in opts]
                    cmd = (td, *flags, "-targets", targets, *td_opts, base)
                    raw = run("target-determinator", *cmd)
                    log.write(raw)
                    labels = os.fsdecode(raw).splitlines()
                    affected.update(line.partition(" Changes:")[0] for line in labels)
                    selection_reason = (
                        f"target-determinator compared {base} with {head}"
                    )
            if checks:
                step = "the query of workspace checks"
                expr = f"kind('.*_test rule', set({' '.join(sorted(checks))}))"
                cmd = ("bazelisk", "query", "--consistent_labels", "--output=label")
                raw = run(step, *cmd, expr)
                if raw.count(b"\n") != len(checks):
                    raise StepFailed(step, 1)
                affected = decide.combine(affected, os.fsdecode(raw).splitlines())
            else:
                affected = sorted(affected, key=os.fsencode)
            target_file.write_text(decide.lines(affected), encoding="utf-8")
            if affected:
                cmd = ("bazelisk", "cquery", "--output=jsonproto", *opts)
                expr = f"attr(tags, '{decide.MANUAL}', {decide.label_set(affected)})"
                raw = run("the cquery of manual tags", *cmd, expr)
                if not decide.tags_safe(os.fsdecode(raw)):
                    reason = (
                        "an affected test is tagged manual, or its tags are unreadable"
                    )
                    return "all", reason, True
        except StepFailed as error:
            log.seek(0)
            show(b"".join(deque(log, maxlen=40)).decode("utf-8", "replace"), stderr)
            step, status = error.args
            if status == 124:
                return "all", f"{step} timed out after {seconds} seconds", True
            return "all", f"{step} failed with exit status {status}", True
    return "selected", selection_reason, True
