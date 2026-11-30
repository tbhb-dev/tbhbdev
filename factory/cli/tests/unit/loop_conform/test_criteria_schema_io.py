import json
import subprocess
from pathlib import Path

from tbhbdev.loop_conform import criteria

SCHEMA = Path(__file__).resolve().parents[3] / "src/tbhbdev/schemas/loop_criteria.cue"

CATALOG: criteria.Catalog = {
    "criteria": [
        {"id": "A", "level": "SHOULD", "checks": ["K1"]},
        {"id": "B", "level": "MUST", "checks": ["K2", "K3"]},
        {"id": "C", "level": "MUST", "checks": ["K3"]},
    ],
    "checks": [
        {"id": "K1", "criteria": ["A"], "input": "pull request body"},
        {"id": "K2", "criteria": ["B"], "input": "commit message"},
        {"id": "K3", "criteria": ["A", "C"], "input": "diff"},
    ],
}


def vets(data: object) -> bool:
    done = subprocess.run(
        ["cue", "vet", "-d", "#Catalog", str(SCHEMA), "json:", "-"],
        input=json.dumps(data),
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    return done.returncode == 0


def test_packaged_file_matches_schema() -> None:
    assert vets(criteria.load())


def test_schema_accepts_a_catalog() -> None:
    assert vets(CATALOG)


def test_schema_refuses_an_unknown_level() -> None:
    level = {"id": "A", "level": "MAY", "checks": ["K1"]}
    bad = dict(CATALOG) | {"criteria": [level]}
    assert not vets(bad)


def test_schema_refuses_a_check_with_no_criteria() -> None:
    check = {"id": "K1", "criteria": list[str](), "input": "diff"}
    bad = dict(CATALOG) | {"checks": [check]}
    assert not vets(bad)
