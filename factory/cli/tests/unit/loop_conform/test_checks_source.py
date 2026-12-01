# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
lazy from pathlib import Path

import pytest

from tbhbdev.loop_conform import checks_source


def write(tmp_path: Path, name: str, source: str) -> Path:
    path = tmp_path / name
    path.write_text(source, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "source",
    [
        'result = {"status": 0}\nflag = "--status"\n',
        '"""The rc key."""\n# "rc": 0\nresource = 1\n',
    ],
)
def test_k10_passes(tmp_path: Path, source: str) -> None:
    write(tmp_path, "loop.py", source)
    assert checks_source.k10(tmp_path).status == "PASS"


@pytest.mark.parametrize(
    ("source", "lines"),
    [
        ('import os\n\nresult = {"rc": 0}\n', ["loop.py:3"]),
        ('a = dict(rc=1)\nb = a["rc"]\n', ["loop.py:1", "loop.py:2"]),
        ('args = ["t", "--rc", "1"]\nother = "--rc=2"\n', ["loop.py:1", "loop.py:2"]),
    ],
)
def test_k10_fails(tmp_path: Path, source: str, lines: list[str]) -> None:
    write(tmp_path, "loop.py", source)
    result = checks_source.k10(tmp_path)
    assert result.status == "FAIL"
    assert all(line in result.reason for line in lines)


def test_k10_reads_a_single_file(tmp_path: Path) -> None:
    path = write(tmp_path, "loop.py", 'x = {"rc": 0}\n')
    assert checks_source.k10(path).status == "FAIL"


@pytest.mark.parametrize(
    "source",
    [
        (
            "import subprocess\n"
            "from subprocess import check_output\n"
            'subprocess.run(["a"], timeout=5)\n'
            'check_output(["b"], timeout=5)\n'
        ),
        'import other\nother.run(["a"])\nrun(["b"])\n',
        'text = "subprocess.run([])"\n',
    ],
)
def test_k18_passes(tmp_path: Path, source: str) -> None:
    write(tmp_path, "loop.py", source)
    assert checks_source.k18(tmp_path).status == "PASS"


def test_k18_fails_a_call_without_a_timeout_and_prints_its_line(
    tmp_path: Path,
) -> None:
    source = 'import subprocess\n\nsubprocess.run(["a"], check=True)\n'
    write(tmp_path, "loop.py", source)
    result = checks_source.k18(tmp_path)
    assert result.status == "FAIL"
    assert "loop.py:3" in result.reason


def test_k18_follows_import_aliases(tmp_path: Path) -> None:
    source = (
        "import subprocess as sp\n"
        "from subprocess import call as invoke\n"
        'sp.check_call(["a"])\n'
        'invoke(["b"])\n'
    )
    write(tmp_path, "loop.py", source)
    result = checks_source.k18(tmp_path)
    assert result.status == "FAIL"
    assert "loop.py:3" in result.reason
    assert "loop.py:4" in result.reason


def test_a_file_that_does_not_parse_fails_the_check(tmp_path: Path) -> None:
    write(tmp_path, "loop.py", "def broken(:\n")
    result = checks_source.k18(tmp_path)
    assert result.status == "FAIL"
    assert "loop.py:1" in result.reason
