# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
lazy from pathlib import Path

from tbhbdev.loop_conform import checks_source


def write(tmp_path: Path, name: str, source: str) -> Path:
    path = tmp_path / name
    path.write_text(source, encoding="utf-8")
    return path


def test_k10_passes_a_loop_without_rc(tmp_path: Path) -> None:
    write(tmp_path, "loop.py", 'result = {"status": 0}\nflag = "--status"\n')
    assert checks_source.k10(tmp_path).status == "PASS"


def test_k10_fails_an_rc_dictionary_key(tmp_path: Path) -> None:
    write(tmp_path, "loop.py", 'import os\n\nresult = {"rc": 0}\n')
    result = checks_source.k10(tmp_path)
    assert result.status == "FAIL"
    assert "loop.py:3" in result.reason


def test_k10_fails_an_rc_keyword_and_subscript(tmp_path: Path) -> None:
    write(tmp_path, "loop.py", 'a = dict(rc=1)\nb = a["rc"]\n')
    result = checks_source.k10(tmp_path)
    assert result.status == "FAIL"
    assert "loop.py:1" in result.reason
    assert "loop.py:2" in result.reason


def test_k10_fails_an_rc_option(tmp_path: Path) -> None:
    write(tmp_path, "loop.py", 'args = ["tool", "--rc", "1"]\nother = "--rc=2"\n')
    result = checks_source.k10(tmp_path)
    assert result.status == "FAIL"
    assert "loop.py:1" in result.reason
    assert "loop.py:2" in result.reason


def test_k10_ignores_rc_in_a_comment_or_docstring_word(tmp_path: Path) -> None:
    write(tmp_path, "loop.py", '"""The rc key."""\n# "rc": 0\nresource = 1\n')
    assert checks_source.k10(tmp_path).status == "PASS"


def test_k10_reads_a_single_file(tmp_path: Path) -> None:
    path = write(tmp_path, "loop.py", 'x = {"rc": 0}\n')
    assert checks_source.k10(path).status == "FAIL"


def test_k18_passes_calls_with_a_timeout(tmp_path: Path) -> None:
    source = (
        "import subprocess\n"
        "from subprocess import check_output\n"
        'subprocess.run(["a"], timeout=5)\n'
        'check_output(["b"], timeout=5)\n'
    )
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


def test_k18_ignores_other_modules_with_the_same_function_name(
    tmp_path: Path,
) -> None:
    write(tmp_path, "loop.py", 'import other\nother.run(["a"])\nrun(["b"])\n')
    assert checks_source.k18(tmp_path).status == "PASS"


def test_k18_ignores_a_call_in_a_string(tmp_path: Path) -> None:
    write(tmp_path, "loop.py", 'text = "subprocess.run([])"\n')
    assert checks_source.k18(tmp_path).status == "PASS"


def test_a_file_that_does_not_parse_fails_the_check(tmp_path: Path) -> None:
    write(tmp_path, "loop.py", "def broken(:\n")
    result = checks_source.k18(tmp_path)
    assert result.status == "FAIL"
    assert "loop.py:1" in result.reason
