"""Remote agent claims, sessions, status, and logs."""

import shlex

from tbhbdev.agent.decisions import runfiles_names as files
from tbhbdev.agent.decisions.remote.remote_shell import (
    FILE_HELPERS,
    owned,
    socket_root,
)


def session(name: str, command: str, sockets_dir: str) -> str:
    return owned(name) + socket_root(sockets_dir) + f"tmux_state {command} ag-{name}\n"


def stop(name: str, sockets_dir: str) -> str:
    """Write the stop file, then close the session.

    Run-host ignores SIGHUP once its harness ended, but reads that file.
    """
    path = f'"$d/{name}{files.STOP}"'
    return (
        owned(name)
        + socket_root(sockets_dir)
        + f"""safe_file {path}
( : > {path} ) || exit "$?"
tmux_state kill-session ag-{name}
"""
    )


def _header(name: str) -> str:
    return f"""field "$d/{name}{files.PHASE}" 756e6b6e6f776e
field "$exit_code_path" -
safe_file "$d/{name}{files.LAUNCHED}"
if test -f "$d/{name}{files.LAUNCHED}"; then printf '1\\n'; else printf '0\\n'; fi
printf '%s\\n' "$present"
"""


def terminal(name: str, sockets_dir: str) -> str:
    receipt = f'"$d/{name}{files.TERMINAL}"'
    # Only probe for a live session when neither terminal file is available.
    return (
        owned(name)
        + FILE_HELPERS
        + _exit_code_path(name)
        + f"""safe_file {receipt}
present=0
if test ! -s {receipt} && test ! -f "$exit_code_path"; then
"""
        + socket_root(sockets_dir)
        + f"tmux_state has-session ag-{name}\n"
        + _exit_code_path(name)
        + "fi\n"
        + _header(name)
        + f"if test -f {receipt}; then head -c 4096 {receipt}; fi\n"
    )


def read(
    name: str,
    sockets_dir: str,
    *,
    answer: bool = False,
    reason: bool = False,
    end_fields: bool = False,
) -> str:
    header = (
        session(name, "has-session", sockets_dir)
        + _exit_code_path(name)
        + _header(name)
    )
    log = f'"$d/{name}{files.LOG}"'
    if end_fields:
        # A missing file reads as "-", the hex of nothing the run could write.
        return header + "".join(
            f'field "$d/{name}.{field}" 2d {files.END_FIELD_BYTES}\n'
            for field in files.END_FIELDS
        )
    if answer:
        return header + answer_text(name)
    if reason:
        return (
            header
            + f"""safe_file {log}
if test -f {log}; then
    awk '/^(push (skipped|refused|failed):|pr not opened:)/ ||
         /^(commit check failed:|no new commit:|review not posted:|split build:)/ {{
             last = $0
         }}
         END {{ if (last != "") print substr(last, 1, 4096) }}' {log}
fi
"""
        )
    return header + f"safe_file {log}\nif test -f {log}; then head -c 65536 {log}; fi\n"


def review_sent(name: str, sockets_dir: str) -> str:
    """Read the run's state, its review marker, and its launch in afakt.

    After the state comes a line with 1 if the run may have posted a review, or an
    empty one. Then comes the last `afakt launch: ` line of the log, if any.
    """
    log = f'"$d/{name}{files.LOG}"'
    return (
        session(name, "has-session", sockets_dir)
        + _exit_code_path(name)
        + _header(name)
        + f"""if test -e "$d/{name}{files.REVIEW_SENT}"; then printf 1; fi
printf '\\n'
if test ! -L {log} && test -f {log}; then
    tail -c 65536 {log} | awk '/^afakt launch: / {{ last = $0 }}
        END {{ if (last != "") print substr(last, 1, 4096) }}'
fi
"""
    )


def log_idle(name: str, minutes: int) -> str:
    """Print 1 when the run's log is absent or unwritten for MINUTES, else 0."""
    log = f'"$d/{name}{files.LOG}"'
    return (
        owned(name)
        + FILE_HELPERS
        + f"""safe_file {log}
if test -f {log} && test -n "$(find {log} -prune -mmin -{minutes})"; then
    printf '0\\n'
else printf '1\\n'; fi
"""
    )


def answer_text(name: str) -> str:
    final, output, plan = (
        f'"$d/{name}{suffix}"' for suffix in (files.FINAL, files.OUT, files.PLAN_OUT)
    )
    return f"""safe_file {final}
safe_file {output}
safe_file {plan}
if test -f {final}; then tail -c 65536 {final}
elif test -f {output}; then tail -c 65536 {output}
elif test -f {plan}; then tail -c 65536 {plan}; fi
"""


def _exit_code_path(name: str) -> str:
    return f"""exit_code_path="$d/{name}{files.EXIT_CODE}"
safe_file "$exit_code_path"
if test ! -f "$exit_code_path"; then
    exit_code_path="$d/{name}{files.LEGACY_EXIT_CODE}"
    safe_file "$exit_code_path"
fi
"""


def run_exit_code(name: str) -> str:
    return (
        _exit_code_path(name)
        + """exit_code=
if test -f "$exit_code_path"; then
    exit_code=$(head -c 5 "$exit_code_path") || exit "$?"
fi
case "$exit_code" in ''|[0-9]|[0-9][0-9]|[0-9][0-9][0-9]) ;; *) exit 65 ;; esac
"""
    )


def failed_log(name: str) -> str:
    log = f'"$d/{name}{files.LOG}"'
    return (
        run_exit_code(name)
        + f"""case "$exit_code" in ''|0) ;; *)
    safe_file {log}
    if test -f {log}; then tail -c 65536 {log}; fi
    exit "$?"
esac
"""
    )


def run_log(name: str) -> str:
    return owned(name) + FILE_HELPERS + failed_log(name) + answer_text(name)


# The supervisor holds the run lock until rescue has published and it has
# written the return code, so a held lock means the return code is not the
# fallback's to write.
LOCK_HELD = (
    'open(my $fh, "<", $ARGV[0]) or exit 65; flock($fh, LOCK_EX | LOCK_NB) or exit 1;'
)


def fallback(name: str, sockets_dir: str) -> str:
    rc, pending, marker, lock = (
        f'"$d/{name}{suffix}"'
        for suffix in (
            files.EXIT_CODE,
            files.EXIT_CODE_PENDING,
            files.FALLBACK,
            files.RUN_LOCK,
        )
    )
    return (
        owned(name)
        + socket_root(sockets_dir)
        + f'tmux_state has-session ag-{name}\ntest "$present" -eq 0 || exit 1\n'
        + _exit_code_path(name)
        + f"""safe_file {pending}
safe_file {marker}
safe_file {lock}
set -C
if test ! -f "$exit_code_path"; then
    if test -f {lock}; then
        perl -MFcntl=:flock -e {shlex.quote(LOCK_HELD)} {lock} || exit "$?"
    fi
    if test ! -f {marker}; then ( : > {marker} ) || exit "$?"; fi
    if test -f {pending}; then
        test ! -L "$d/trash" || exit 65
        mkdir -p "$d/trash" || exit "$?"
        stale=$(mktemp -d "$d/trash/{name}-pending.XXXXXXXX") || exit "$?"
        mv {pending} "$stale/" || exit "$?"
    fi
    printf '137\\n' > {pending} && mv -n {pending} {rc}
fi
"""
    )
