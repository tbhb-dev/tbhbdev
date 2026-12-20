"""Run the version, repository, and resource probes in a shell."""

import fcntl
import os
import signal
import subprocess
import sys
from dataclasses import replace
lazy from pathlib import Path

import pytest

from tbhbdev.agent import admission
from tbhbdev.agent.decisions import limits, remote_host
from tbhbdev.testing.builders.agent import LINUX
from tbhbdev.testing.builders.agent_driver import write_standalone_fake
from tbhbdev.testing.builders.remote_script import execute


def test_script_prints_the_numbers_of_this_host() -> None:
    script = remote_host.limits()
    assert script.startswith("# tbhbdev-limits\n")
    done = subprocess.run(
        ["/bin/sh", "-c", script], capture_output=True, text=True, check=True
    )
    assert isinstance(limits.parse(done.stdout), limits.Reading)


def test_limits_appends_total_and_recent_counts_and_falls_back_on_older_hosts(
    host: Path,
) -> None:
    two_counts = (
        "import sys\n"
        "assert sys.argv[1:] == "
        "['agent', 'admitted', '--', 'agent', 'ops']\n"
        "print('5 2')\n"
    )
    cases = [
        ("tbhbdev", two_counts, (5, 2)),
        ("tbhbdev-one-number", "print('3')\n", (3, 3)),
        ("tbhbdev-old", "import sys\nsys.exit(2)\n", (0, 0)),
    ]
    for name, body, counts in cases:
        write_standalone_fake(host / f"bin/{name}", body)
        result = execute(
            remote_host.limits(replace(LINUX, tbhbdev=str(host / f"bin/{name}")))
        )
        assert result.returncode == 0, result.stderr
        found, total, recent = limits.parse_probe(result.stdout.decode())
        assert isinstance(found, limits.Reading)
        assert (total, recent) == counts


def test_stalled_admitted_exits_while_the_guard_is_held(tmp_path: Path) -> None:
    code = """
import sys
from pathlib import Path
from tbhbdev.agent import admission
admission.ROOT = Path(sys.argv[1])
sys.exit(admission.count_main([], "example agent admitted"))
"""
    with (tmp_path / "admission.lock").open("w") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        result = subprocess.run(
            [sys.executable, "-c", code, str(tmp_path)],
            capture_output=True,
            check=False,
            timeout=admission.COUNT_SECONDS + 10,
        )
    assert result.returncode == -signal.SIGALRM, result.stderr
    assert not result.stdout


def test_limits_stops_a_stalled_remote_cli_on_the_launch_budget(host: Path) -> None:
    cli = host / "bin/tbhbdev"
    write_standalone_fake(cli, "import time\ntime.sleep(3)\nprint('1 1')\n")
    script = remote_host.limits(replace(LINUX, tbhbdev=str(cli)), timeout=0.2)
    result = execute(script)
    assert result.returncode == 124, result.stderr
    assert len(result.stdout.splitlines()) == 1


@pytest.mark.parametrize(
    "key", ["vm.loadavg", "hw.logicalcpu", "hw.memsize", "vm.swapusage"]
)
def test_a_failed_macos_read_ends_the_script_nonzero(key: str) -> None:
    script = remote_host.limits()
    lines = [x for x in script.splitlines() if f"sysctl -n {key})" in x]
    assert len(lines) == 1
    assert lines[0].endswith("|| exit 1")
    if sys.platform == "darwin":
        broken = script.replace(f"sysctl -n {key}", "false")
        done = subprocess.run(
            ["/bin/sh", "-c", broken], capture_output=True, text=True, check=False
        )
        assert (done.returncode, done.stdout) == (1, "")


def run_script(script: str) -> tuple[int, str]:
    done = subprocess.run(
        ["/bin/sh", "-c", script], capture_output=True, text=True, check=False
    )
    return done.returncode, done.stdout


@pytest.mark.parametrize(
    "text", ["read l _ < /proc/loadavg", "c=$(nproc)", "v=$(vm_stat)"]
)
def test_every_other_read_ends_the_script_nonzero_too(text: str) -> None:
    lines = [x for x in remote_host.limits().splitlines() if text in x]
    assert len(lines) == 1
    assert lines[0].endswith("|| exit 1")


@pytest.mark.skipif(sys.platform != "linux", reason="reads /proc")
@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("/proc/loadavg", "/nonexistent"),
        ("$(nproc)", "$(false)"),
    ],
)
def test_a_failed_linux_read_ends_the_script_nonzero(old: str, new: str) -> None:
    script = remote_host.limits().replace(old, new)
    assert run_script(script) == (1, "")


MEMINFO = {
    "MemTotal": "10 kB",
    "MemAvailable": "5 kB",
    "SwapTotal": "0 kB",
    "SwapFree": "0 kB",
}


@pytest.mark.skipif(sys.platform != "linux", reason="reads /proc")
@pytest.mark.parametrize("field", list(MEMINFO))
@pytest.mark.parametrize("damage", ["missing", "empty", "word"])
def test_each_linux_memory_field_must_be_a_number(
    field: str, damage: str, tmp_path: Path
) -> None:
    lines = {
        name: {"missing": None, "empty": f"{name}:", "word": f"{name}: x kB"}[damage]
        if name == field
        else f"{name}: {value}"
        for name, value in MEMINFO.items()
    }
    (tmp_path / "meminfo").write_text(
        "".join(f"{line}\n" for line in lines.values() if line)
    )
    script = remote_host.limits().replace("/proc/meminfo", str(tmp_path / "meminfo"))
    assert run_script(script) == (1, "")


@pytest.mark.skipif(sys.platform != "linux", reason="reads /proc")
def test_a_swapless_linux_host_with_zero_fields_is_readable(tmp_path: Path) -> None:
    (tmp_path / "meminfo").write_text(
        "".join(f"{name}: {value}\n" for name, value in MEMINFO.items())
    )
    script = remote_host.limits().replace("/proc/meminfo", str(tmp_path / "meminfo"))
    code, out = run_script(script)
    assert code == 0
    reading = limits.parse(out)
    assert isinstance(reading, limits.Reading)
    assert reading.memory_available == 5


def macos_script(level: str) -> str:
    fake = f"""\
sysctl() {{
    case "$2" in
        vm.loadavg) echo '{{ 0.5 1 2 }}';;
        hw.logicalcpu) echo '8';;
        hw.memsize) echo '8589934592';;
        vm.swapusage) echo 'total = 4.00M  used = 1.00M  free = 3.00M';;
        kern.memorystatus_vm_pressure_level) echo '{level}';;
    esac
}}
vm_stat() {{
    printf '%s\\n' 'Mach Virtual Memory Statistics: (page size of 16384 bytes)' \
        'Pages free: 10.' 'Pages inactive: 20.' 'Pages speculative: 3.' \
        'Pages purgeable: 2.' 'Pages active: 100.'
}}
"""
    return fake + remote_host.limits().replace("$(uname -s)", "Darwin")


@pytest.mark.parametrize(
    ("answer", "expected"), [("2", 2.0), ("4", 4.0), ("", None), ("x", None)]
)
def test_macos_reads_four_page_counts_and_the_pressure_level(
    answer: str, expected: float | None
) -> None:
    code, out = run_script(macos_script(answer))
    assert code == 0
    assert len(out.split()) == 8
    assert out.split()[-1] == "-"
    assert limits.parse(out) == limits.Reading(
        0.5, 8, 8388608, 560, 4096, 1024, expected
    )


PRESSURE = (
    "some avg10=%s avg60=0.10 avg300=0.00 total=1\n"
    "full avg10=0.00 avg60=0 avg300=0 total=0\n"
)


@pytest.mark.skipif(sys.platform != "linux", reason="reads /proc")
@pytest.mark.parametrize(
    ("text", "expected", "second_counter", "swap_in"),
    [
        (PRESSURE % "12.50", 12.5, "pswpin 5100", None),
        (PRESSURE % "0.00", 0.0, "pswpin 5100", None),
        ("full avg10=3.00 avg60=0 avg300=0 total=0\n", None, "pswpin 100", 0.0),
        ("some garbage\n", None, "pswpin 5100", 5000.0),
        (PRESSURE % ".", None, "pswpin 5100", 5000.0),
        (None, None, "pswpin 5100", 5000.0),
        (None, None, "pswpin 99", None),
        (None, None, "pswpin x", None),
        (None, None, None, None),
    ],
)
def test_linux_uses_some_avg10_or_samples_swap_in(
    text: str | None,
    expected: float | None,
    second_counter: str | None,
    swap_in: float | None,
    tmp_path: Path,
) -> None:
    (tmp_path / "meminfo").write_text(
        "".join(f"{name}: {value}\n" for name, value in MEMINFO.items())
    )
    pressure = tmp_path / "pressure"
    if text is not None:
        pressure.write_text(text)
    vmstat = tmp_path / "vmstat"
    if second_counter is not None:
        vmstat.write_text("pswpin 100\n")
    sleep = f"""sleep() {{ test "$1" = 1 && echo '{second_counter}' > "{vmstat}"; }}
"""
    script = (
        remote_host.limits()
        .replace("/proc/meminfo", str(tmp_path / "meminfo"))
        .replace("/proc/pressure/memory", str(pressure))
        .replace("/proc/vmstat", str(vmstat))
    )
    code, out = run_script(sleep + script)
    assert code == 0
    assert len(out.split()) == 8
    found = limits.parse(out)
    assert isinstance(found, limits.Reading)
    assert (found.pressure, found.swap_in) == (expected, swap_in)
    if expected is not None:
        assert vmstat.read_text() == "pswpin 100\n"


@pytest.mark.skipif(sys.platform != "darwin", reason="reads sysctl and vm_stat")
@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("$(vm_stat)", "$(echo 'Pages free: 5.'; false)"),
        (
            "$(vm_stat)",
            "$(echo 'Mach Virtual Memory Statistics: (page size of 16384 bytes)')",
        ),
        ("sysctl -n vm.swapusage", "echo 'total =  used = 5.00M  free = 1.00M'"),
        ("sysctl -n vm.swapusage", "echo 'garbage'"),
    ],
)
def test_a_partial_macos_read_ends_the_script_nonzero(old: str, new: str) -> None:
    assert run_script(remote_host.limits().replace(old, new)) == (1, "")


@pytest.mark.parametrize(
    ("fit", "repaired_delta", "expected_unfit"),
    [
        (False, None, True),
        (False, 10, True),
        (False, -10, True),
        (True, None, False),
    ],
)
def test_fitness_check_honors_fit_false_regardless_of_legacy_marker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fit: bool,
    repaired_delta: int | None,
    expected_unfit: bool,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    state = tmp_path / ".local/state/tbhbdev"
    state.mkdir(parents=True)
    fitness = state / "host-fitness.json"
    fitness.write_text('{"fit": false}\n' if not fit else '{"fit": true}\n')
    os.utime(fitness, (1000, 1000))
    if repaired_delta is not None:
        repaired = state / "host-repaired"
        repaired.touch()
        os.utime(repaired, (1000 + repaired_delta, 1000 + repaired_delta))
    code, out = run_script(remote_host.FITNESS_CHECK)
    assert code == 0
    assert (out.strip() == "unfit") is expected_unfit
