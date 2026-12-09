import json
lazy from pathlib import Path

import pytest

from scripts.generate_content_fixtures import CASES, generate, load_writers

_WRITERS = """
def split_issue_record(markdown):
    if "bad" in markdown:
        raise ValueError("bad record")
    return markdown, None


def render_issue_body(body, record):
    return body + json.dumps(record)


def normalize(markdown, *, object, variant, metadata):
    return {"object": object, "variant": variant, "metadata": metadata}


import json
"""


def test_generate_writes_an_input_and_output_for_every_case(tmp_path: Path) -> None:
    generate(load_writers(_WRITERS), tmp_path)
    for function, cases in CASES.items():
        for name, arguments in cases.items():
            written = tmp_path / function / f"{name}.input.json"
            assert json.loads(written.read_text("utf-8")) == arguments
            assert (tmp_path / function / f"{name}.output.json").is_file()


def test_generate_records_a_refusal_as_an_error(tmp_path: Path) -> None:
    refusing = _WRITERS.replace('"bad" in markdown', "True")
    generate(load_writers(refusing), tmp_path)
    output = tmp_path / "split_issue_record" / "no-record.output.json"
    assert json.loads(output.read_text("utf-8")) == {
        "error": "ValueError",
        "message": "bad record",
    }


def test_generate_replaces_stale_fixtures(tmp_path: Path) -> None:
    stale = tmp_path / "normalize" / "removed.output.json"
    stale.parent.mkdir()
    stale.write_text("{}", "utf-8")
    generate(load_writers(_WRITERS), tmp_path)
    assert not stale.exists()


def test_generate_is_repeatable(tmp_path: Path) -> None:
    writers = load_writers(_WRITERS)
    generate(writers, tmp_path)
    first = {p: p.read_bytes() for p in tmp_path.rglob("*.json")}
    generate(writers, tmp_path)
    assert {p: p.read_bytes() for p in tmp_path.rglob("*.json")} == first


def test_load_writers_rejects_source_that_does_not_compile() -> None:
    with pytest.raises(SyntaxError):
        load_writers("def (")
