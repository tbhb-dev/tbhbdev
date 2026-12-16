"""Exercise remote run claims, sessions, status, and logs."""

import fcntl
import os
import shlex
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import transport
from tbhbdev.agent.decisions.remote import remote_run
from tbhbdev.support import ssh
from tbhbdev.testing.builders.agent import LINUX, settings
from tbhbdev.testing.builders.agent_driver import write_standalone_fake
from tbhbdev.testing.builders.remote_script import (
    execute,
    execute_ssh,
    no_session,
    with_test_paths,
)

if TYPE_CHECKING:
    from pytest_mock import MockerFixture


@pytest.mark.parametrize("error", ["unrelated failure", "missing"])
@pytest.mark.parametrize("os_name", ["Linux", "Darwin"])
def test_tmux_error_never_writes_rc(host: Path, error: str, os_name: str) -> None:
    write_standalone_fake(host / "bin/uname", f"print({os_name!r})\n")
    if error != "missing":
        write_standalone_fake(
            host / "bin/tmux",
            "import sys\nsys.stderr.write('unrelated failure')\nsys.exit(1)\n",
        )
    else:
        # A fixed PATH containing only scratch tools also tests a missing tmux.
        for name in ("mkdir", "chmod", "mv", "find", "id", "cat"):
            program = next(
                p
                for p in (
                    Path("/usr/bin") / name,
                    Path("/bin") / name,
                )
                if p.exists()
            )
            (host / "bin" / name).symlink_to(program)
        os.environ["PATH"] = str(host / "bin")
    result = execute(remote_run.fallback("sample", settings().sockets_dir))
    assert result.returncode == 75
    assert not (host / "state/tbhbdev/agent-runs/sample.exit_code").exists()


def test_fallback_leaves_the_return_code_while_the_run_lock_is_held(host: Path) -> None:
    write_standalone_fake(
        host / "bin/tmux",
        'import sys\nsys.stderr.write("no server running on example")\nsys.exit(1)\n',
    )
    runs = host / "state/tbhbdev/agent-runs"
    with (runs / "sample.run.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        held = execute(remote_run.fallback("sample", settings().sockets_dir))
    assert held.returncode == 1
    assert not (runs / "sample.exit_code").exists()
    released = execute(remote_run.fallback("sample", settings().sockets_dir))
    assert released.returncode == 0
    assert (runs / "sample.exit_code").read_text() == "137\n"


@pytest.mark.parametrize("suffix", ["rc", "exit_code"])
def test_session_is_checked_before_exit_code(host: Path, suffix: str) -> None:
    write_standalone_fake(
        host / "bin/tmux",
        "import os, sys\nfrom pathlib import Path\n"
        "root = Path(os.environ['XDG_STATE_HOME'])\n"
        f"(root / 'tbhbdev/agent-runs/sample.{suffix}').write_text('0')\n"
        'sys.stderr.write("can\'t find session: ag-sample\\n")\nsys.exit(1)\n',
    )
    result = execute(remote_run.read("sample", settings().sockets_dir))
    assert result.returncode == 0
    assert result.stdout.splitlines()[1] == b"30"


@pytest.mark.parametrize(
    "case",
    [
        (".phase", b"running\n0\n1\n1", False, None),
        (".exit_code", b"256", False, None),
        (".exit_code", b"x", False, None),
        (".out", b"answer\xff", True, "answer\ufffd"),
        (".plan.out", None, True, None),
        (".log", b"\x1b[31m hello\x07", False, "[31m hello"),
        (".log", None, False, None),
    ],
)
def test_untrusted_run_files(
    host: Path,
    mocker: MockerFixture,
    case: tuple[str, bytes | None, bool, str | None],
) -> None:
    suffix, content, answer, expected = case
    write_standalone_fake(
        host / "bin/tmux",
        "import sys\n"
        'sys.stderr.write("can\'t find session: ag-sample\\n")\nsys.exit(1)\n',
    )
    path = host / "state/tbhbdev/agent-runs" / ("sample" + suffix)
    if content is None:
        target = host / "other-file"
        target.write_text("must never read this")
        path.symlink_to(target)
    else:
        path.write_bytes(content)

    mocker.patch.object(ssh, "execute", execute_ssh)
    if expected is None:
        with pytest.raises((ValueError, ssh.TransportError)):
            transport.read(
                settings(),
                LINUX,
                ("sample", "example-owner"),
                answer=answer,
            )
    else:
        assert (
            transport.read(
                settings(),
                LINUX,
                ("sample", "example-owner"),
                answer=answer,
            ).text
            == expected
        )


def test_read_defaults_to_bounded_log(host: Path) -> None:
    state = host / "state/tbhbdev/agent-runs"
    (state / "sample.log").write_bytes(b"L" * 70000)
    (state / "sample.out").write_bytes(b"O" * 70000)
    write_standalone_fake(
        host / "bin/tmux",
        'import sys\nsys.stderr.write("no server running on example")\nsys.exit(1)\n',
    )
    result = execute(remote_run.read("sample", settings().sockets_dir))
    assert result.returncode == 0
    assert result.stdout.split(b"\n", 4)[4] == b"L" * 65536
    result = execute(remote_run.read("sample", settings().sockets_dir, answer=True))
    assert result.returncode == 0
    assert result.stdout.split(b"\n", 4)[4] == b"O" * 65536


def test_read_split_plan_output_and_reason(host: Path) -> None:
    no_session(host)
    state = host / "state/tbhbdev/agent-runs"
    (state / "sample.plan.out").write_bytes(b"P" * 70000)
    plan_ans = execute(remote_run.read("sample", settings().sockets_dir, answer=True))
    assert plan_ans.returncode == 0
    assert plan_ans.stdout.split(b"\n", 4)[4] == b"P" * 65536
    (state / "sample.out").write_bytes(b"build answer\n")
    build_ans = execute(remote_run.read("sample", settings().sockets_dir, answer=True))
    assert build_ans.returncode == 0
    assert build_ans.stdout.split(b"\n", 4)[4] == b"build answer\n"
    (state / "sample.log").write_text("split build: 0 plan files\n")
    reason = execute(remote_run.read("sample", settings().sockets_dir, reason=True))
    assert reason.returncode == 0
    assert reason.stdout.split(b"\n", 4)[4] == b"split build: 0 plan files\n"


def test_session_target_never_matches_another_runs_prefix(host: Path) -> None:
    marker = host / "other-session-stopped"
    write_standalone_fake(
        host / "bin/tmux",
        "import sys\nfrom pathlib import Path\n"
        "if sys.argv[-1] == '=ag-sample':\n"
        '    sys.stderr.write("can\'t find session: ag-sample")\n'
        "    sys.exit(1)\n"
        f"Path({str(marker)!r}).write_text('stopped ag-sample-other')\n",
    )
    result = execute(
        remote_run.session("sample", "kill-session", settings().sockets_dir)
    )
    assert result.returncode == 0
    assert not marker.exists()


def test_real_ssh_shell_quoting(host: Path) -> None:
    no_session(host)
    state = host / "state/tbhbdev/agent-runs"
    (state / "sample.log").write_text("literal ' $() ; bytes\n")
    script = with_test_paths(remote_run.read("sample", settings().sockets_dir))
    # The first shell parses the ssh command string; the second runs the script.
    result = subprocess.run(
        ["/bin/sh", "-c", shlex.join(("/bin/sh", "-c", script))],
        input=b"example-owner\n",
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0
    assert result.stdout.endswith(b"literal ' $() ; bytes\n")


def test_terminal_script_reads_receipts_and_probes_tmux_only_when_needed(
    host: Path,
) -> None:
    state = host / "state/tbhbdev/agent-runs"
    write_standalone_fake(
        host / "bin/tmux",
        "import sys\nsys.stderr.write('unrelated failure')\nsys.exit(1)\n",
    )
    receipt = '{"outcome":"success","cause":"ok","exit_code":0}\n'
    (state / "sample.terminal.json").write_text(receipt)
    script = remote_run.terminal("sample", settings().sockets_dir)

    with_receipt = execute(script)
    assert with_receipt.returncode == 0
    assert with_receipt.stdout.split(b"\n", 4) == [
        b"756e6b6e6f776e",
        b"-",
        b"0",
        b"0",
        receipt.encode(),
    ]

    (state / "sample.terminal.json").unlink()
    (state / "sample.exit_code").write_text("137\n")
    lost = execute(script)
    assert lost.returncode == 0
    assert lost.stdout.split(b"\n", 4) == [
        b"756e6b6e6f776e",
        b"3133370a",
        b"0",
        b"0",
        b"",
    ]

    (state / "sample.exit_code").unlink()
    assert execute(script).returncode == 75
    no_session(host)
    absent = execute(script)
    assert absent.returncode == 0
    assert absent.stdout.split(b"\n", 4) == [
        b"756e6b6e6f776e",
        b"-",
        b"0",
        b"0",
        b"",
    ]
