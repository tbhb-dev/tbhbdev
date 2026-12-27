"""Check the go-vanity deploy workflow's trigger, order, and credentials."""

import re
from pathlib import Path
from typing import cast

import pytest
import yaml

WORKSPACE = next(
    parent.parent
    for parent in Path(__file__).resolve().parents
    if parent.name == "factory"
)
WORKFLOW = WORKSPACE / ".github/workflows/go-vanity-deploy.yml"


def _workflow() -> dict[str | bool, dict[str, object]]:
    return cast(
        "dict[str | bool, dict[str, object]]",
        yaml.safe_load(WORKFLOW.read_text()),
    )


def _push() -> dict[str, list[str]]:
    # YAML 1.1 reads the bare key `on` as True.
    return cast("dict[str, dict[str, list[str]]]", _workflow()[True])["push"]


def _job(name: str) -> dict[str, object]:
    return cast("dict[str, dict[str, object]]", _workflow()["jobs"])[name]


def _matches(pattern: str, path: str) -> bool:
    """Match a path against a GitHub path filter, where `**` crosses `/`."""
    regex = re.escape(pattern).replace(r"\*\*", ".*").replace(r"\*", "[^/]*")
    return re.fullmatch(regex, path) is not None


def _deploy_env(job: str) -> dict[str, str]:
    steps = cast("list[dict[str, object]]", _job(job)["steps"])
    step = next(s for s in steps if s.get("id") == "deploy")
    return cast("dict[str, str]", step["env"])


@pytest.mark.parametrize(
    ("path", "deploys"),
    [
        ("factory/go-vanity/src/vanity.ts", True),
        ("factory/go-vanity/wrangler.jsonc", True),
        ("docs/standards/typescript-service.md", False),
        ("factory/cache-server/handler/src/cache.ts", False),
        (".github/workflows/ci.yml", False),
    ],
)
def test_the_path_filter_selects_the_go_vanity_sources(
    path: str, deploys: bool
) -> None:
    push = _push()
    assert push["branches"] == ["main"]
    assert any(_matches(p, path) for p in push["paths"]) is deploys


def test_production_waits_for_staging() -> None:
    assert _job("production")["needs"] == "staging"
    assert "needs" not in _job("staging")


@pytest.mark.parametrize(
    ("job", "environment"),
    [
        ("staging", "go-vanity-staging"),
        ("production", "go-vanity-production"),
    ],
)
def test_each_deploy_reads_its_token_from_its_own_environment(
    job: str, environment: str
) -> None:
    assert _job(job)["environment"] == environment
    env = _deploy_env(job)
    name = "CLOUDFLARE_API_TOKEN"
    assert env[name] == f"${{{{ secrets.{name} }}}}"


def test_both_deploys_check_every_module_before_and_after_the_move() -> None:
    text = WORKFLOW.read_text()
    assert 'pre_deploy = ["//factory/go-vanity/e2e:check"]' in text
    assert 'post_deploy = ["//factory/go-vanity/e2e:check"]' in text
