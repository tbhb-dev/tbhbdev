"""Tests for the reviewed dependency allowance that the design report reads."""

import json
from pathlib import Path

# The Go workspace dependencies of the base, and of the base with the db module
# (golang-migrate, embedded-postgres and lib/pq) added, as `gometrics` counts them.
BASE = {"direct": 31, "transitive": 332}
DB_HEAD = {"direct": 34, "transitive": 439}
DB_MODULES = {
    "github.com/fergusstrange/embedded-postgres",
    "github.com/golang-migrate/migrate/v4",
    "github.com/lib/pq",
}


def test_design_report_allows_the_db_module_dependencies() -> None:
    allowance: dict[str, dict[str, int | str]] = json.loads(
        Path("dependency_allowance.json").read_text(encoding="utf-8")
    )
    # The report adds the entry of each module the head adds to the base count.
    listed = [entry for name, entry in allowance.items() if name in DB_MODULES]
    assert listed
    assert all(str(entry["reason"]).strip() for entry in listed)
    for key, count in DB_HEAD.items():
        assert BASE[key] + sum(int(entry[key]) for entry in listed) >= count
