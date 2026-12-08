"""The Python reader and the CUE schema agree with the shared settings fixtures."""

import subprocess
import tomllib
from pathlib import Path

import pytest
from cue_fixtures import review_cue as review_cue  # noqa: PLC0414

from tbhbdev import cue_runtime
from tbhbdev.analytics.decisions.config import parse

pytestmark = pytest.mark.usefixtures("review_cue")  # noqa: V107

SCHEMAS = Path(__file__).resolve().parents[4] / "schemas"
FIXTURES = sorted((SCHEMAS / "testdata" / "analytics-settings").glob("*.toml"))


@pytest.mark.parametrize("fixture", FIXTURES, ids=lambda path: path.stem)
def test_python_reader_matches_fixture(fixture: Path) -> None:
    table = tomllib.loads(fixture.read_text())
    if fixture.stem.startswith("valid_"):
        parse(table)
    else:
        with pytest.raises(ValueError, match=r"^\[analytics\] "):
            parse(table)


@pytest.mark.parametrize("fixture", FIXTURES, ids=lambda path: path.stem)
def test_schema_matches_fixture(fixture: Path) -> None:
    done = subprocess.run(
        [
            str(cue_runtime.resolve()),
            "vet",
            "-c",
            "-d",
            "#Analytics",
            "analytics.cue",
            str(fixture),
        ],
        cwd=SCHEMAS,
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert (done.returncode == 0) is fixture.stem.startswith("valid_"), done.stderr
