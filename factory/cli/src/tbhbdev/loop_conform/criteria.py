"""Loop standard criteria and checks, read from `criteria.json`."""

import json
from importlib.resources import files
from typing import TypedDict, cast


class Criterion(TypedDict):
    id: str
    level: str
    checks: list[str]


class Check(TypedDict):
    id: str
    criteria: list[str]
    input: str


class Catalog(TypedDict):
    criteria: list[Criterion]
    checks: list[Check]


def load() -> Catalog:
    """Return the packaged criteria and checks."""
    text = files("tbhbdev.loop_conform").joinpath("criteria.json").read_text("utf-8")
    return cast("Catalog", json.loads(text))


def must_checks(catalog: Catalog) -> list[Check]:
    """Return the checks that cover a MUST criterion, in check order."""
    must = {c["id"] for c in catalog["criteria"] if c["level"] == "MUST"}
    return [
        check for check in catalog["checks"] if must.intersection(check["criteria"])
    ]
