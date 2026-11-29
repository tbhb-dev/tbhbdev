"""Check the github-activity dashboard and its provisioning files."""

import json
import re
from pathlib import Path

from tbhbops.o11y import smoke_access as a

ROOT = next(p for p in Path(__file__).parents if (p / "o11y").is_dir()) / "o11y"
GRAFANA = ROOT / "config/grafana"


def expressions() -> list[str]:
    dashboard = json.loads(
        (GRAFANA / "dashboards/general/github-activity.json").read_text()
    )
    return [t["expr"] for p in dashboard["panels"] for t in p.get("targets", [])]


def test_uid_constant_names_the_dashboard() -> None:
    dashboard = json.loads(
        (GRAFANA / "dashboards/general/github-activity.json").read_text()
    )
    assert dashboard["uid"] == a.GITHUB_ACTIVITY
    assert a.DASHBOARD_FILES[a.GITHUB_ACTIVITY] == "github-activity.json"


def test_panels_count_the_first_sample_of_a_new_counter() -> None:
    exprs = expressions()
    assert len(exprs) == 9
    assert not [e for e in exprs if "increase(" in e]
    assert all("or" in e and "* 0" in e for e in exprs)


def test_rollback_removes_the_dashboard() -> None:
    provider = (GRAFANA / "provisioning/dashboards/dashboards.yaml").read_text()
    assert re.search(r"^\s+disableDeletion: false$", provider, re.MULTILINE)
