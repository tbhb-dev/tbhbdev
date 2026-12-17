"""Keep the deploy agent role rendering a config with a Compose file and check per component."""

import base64
import json
import shlex
from pathlib import Path

import jinja2
import pytest
import yaml
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar, trust_as_template

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
ROLE = ANSIBLE / "roles" / "deploy_agent"
LOADER = DataLoader()
ROLE_DEFAULTS = LOADER.load_from_file(
    str(ROLE / "defaults/main.yml"), trusted_as_template=True
)
ROLE_VARS = LOADER.load_from_file(str(ROLE / "vars/main.yml"), trusted_as_template=True)
MAIN = LOADER.load_from_file(str(ROLE / "tasks/main.yml"), trusted_as_template=True)
COMPONENTS = {
    "api": {"app": "api", "check": "http://api.dqt.example/v1/version"},
    "events": {"app": "events", "check": "http://events.dqt.example/version"},
    "frontend": {
        "app": "bff-web",
        "check": "http://factory.dqt.example/api/v1/version",
    },
}


def _render(name: str, **overrides: object) -> str:
    variables = {
        "ansible_managed": "managed",
        "deploy_agent_environment": "dqt",
        "deploy_agent_key": "a2V5",
        "deploy_agent_lock_url": "http://locks.example/dqt.json",
        "deploy_agent_components": COMPONENTS,
        **ROLE_DEFAULTS,
        **ROLE_VARS,
        **overrides,
    }
    text = (ROLE / "templates" / name).read_text()
    return str(
        Templar(loader=LOADER, variables=variables).template(trust_as_template(text))
    )


def test_the_config_has_compose_and_checks_for_every_component() -> None:
    config = json.loads(_render("config.json.j2"))
    assert config["environment"] == "dqt"
    assert config["key"] == "a2V5"
    assert config["lock_url"] == "http://locks.example/dqt.json"
    assert config["listen"] == ROLE_DEFAULTS["deploy_agent_listen"]
    assert config["compose"] == {
        name: f"{ROLE_VARS['deploy_agent_dir']}/compose/{name}.yaml"
        for name in COMPONENTS
    }
    assert config["checks"] == {
        name: component["check"]
        for name, component in COMPONENTS.items()
        if "check" in component
    }


@pytest.mark.parametrize(
    ("override", "expected"),
    [
        ({}, "http://127.0.0.1:18083/bff/macos/v1/version"),
        (
            {"check": "http://127.0.0.1:19083/bff/macos/v1/version"},
            "http://127.0.0.1:19083/bff/macos/v1/version",
        ),
    ],
)
def test_the_macos_app_defaults_to_its_loopback_version_check(
    override: dict[str, str], expected: str
) -> None:
    components = {"bff-macos": {"app": "bff-macos", **override}}
    templar = _templar(deploy_agent_components=components)
    checks = MAIN[0]["ansible.builtin.assert"]["that"]
    assert all(templar.evaluate_expression(check) for check in checks)
    config = json.loads(_render("config.json.j2", deploy_agent_components=components))
    assert config["checks"] == {"bff-macos": expected}


def test_the_unit_runs_the_agent_on_the_config() -> None:
    unit = _render("tbhbdev-deploy.service.j2")
    assert (
        f"ExecStart={ROLE_VARS['deploy_agent_binary']} agent "
        f"{ROLE_VARS['deploy_agent_dir']}/config.json"
    ) in unit
    assert "Restart=on-failure" in unit


def test_a_component_without_a_default_requires_a_check_except_the_database() -> None:
    templar = _templar(
        deploy_agent_components={**COMPONENTS, "web": {"app": "web"}},
    )
    checks = MAIN[0]["ansible.builtin.assert"]["that"]
    assert not all(templar.evaluate_expression(check) for check in checks)
    templar = _templar(
        deploy_agent_components={**COMPONENTS, "db": {"app": "db"}},
    )
    assert all(templar.evaluate_expression(check) for check in checks)


@pytest.mark.parametrize("check", [None, "https://factory.example/bff/ios/v1/version"])
def test_ios_deploy_config_has_a_version_check(check: str | None) -> None:
    ios = {"app": "bff-ios"}
    if check is not None:
        ios["check"] = check
    components = {**COMPONENTS, "bff-ios": ios}
    templar = _templar(**ROLE_VARS, deploy_agent_components=components)
    config = json.loads(_render("config.json.j2", deploy_agent_components=components))
    assert config["checks"]["bff-ios"] == (
        check or "http://127.0.0.1:18084/bff/ios/v1/version"
    )
    checks = MAIN[0]["ansible.builtin.assert"]["that"]
    assert all(templar.evaluate_expression(expr) for expr in checks)


@pytest.mark.parametrize("name", sorted(COMPONENTS))
def test_each_component_names_an_app_with_a_compose_file(name: str) -> None:
    app = COMPONENTS[name]["app"]
    assert (ANSIBLE.parent / "apps" / app / "compose.yaml").is_file()


def test_the_playbook_targets_the_deploy_agent_group() -> None:
    plays = yaml.safe_load((ANSIBLE / "playbooks/deploy-agent.yml").read_text())
    assert plays[0]["hosts"] == "deploy_agent"
    assert plays[0]["roles"] == ["deploy_agent"]


DATABASE = {
    "deploy_agent_database_password_ref": "op://vault/factory_app/password",
    "deploy_agent_lookup_command": "fake-lookup",
    "deploy_agent_database_address": "pgbouncer:6432",
}


def _task(name: str) -> dict:
    return next(task for task in MAIN if task["name"] == name)


def _templar(**variables: object) -> Templar:
    return Templar(
        loader=LOADER,
        variables={
            "deploy_agent_components": COMPONENTS,
            **ROLE_VARS,
            **variables,
        },
    )


def test_the_database_url_is_rendered_from_the_factory_app_credentials() -> None:
    task = _task("Write the database URL for the api and db components")
    copy = task["ansible.builtin.copy"]
    templar = _templar(**DATABASE)
    commands = []

    def lookup(_plugin: str, command: str) -> str:
        commands.append(command)
        return "p/w:@x y"

    environment = jinja2.Environment(
        undefined=jinja2.StrictUndefined, keep_trailing_newline=True
    )
    environment.globals["lookup"] = lookup
    environment.filters["quote"] = shlex.quote
    assert environment.from_string(copy["content"]).render(**DATABASE) == (
        "postgres://factory_app:p%2Fw%3A%40x%20y@pgbouncer:6432/factory\n"
    )
    assert commands == ["fake-lookup op://vault/factory_app/password"]
    assert templar.template(trust_as_template(copy["dest"])) == (
        f"{ROLE_VARS['deploy_agent_dir']}/compose/.secrets/database_url"
    )
    assert (copy["owner"], copy["group"], copy["mode"]) == ("65532", "65532", "0400")
    assert task["no_log"] is True
    assert task["diff"] is False
    assert templar.evaluate_expression(task["when"])
    assert _templar(deploy_agent_components={"db": {"app": "db"}}).evaluate_expression(
        task["when"]
    )
    assert not _templar(deploy_agent_components={}).evaluate_expression(task["when"])


@pytest.mark.parametrize("missing", sorted(DATABASE))
def test_an_api_or_db_component_without_database_credentials_is_refused(
    missing: str,
) -> None:
    checks = _task("Require the database credentials for the api and db components")[
        "ansible.builtin.assert"
    ]["that"]
    complete = _templar(**DATABASE)
    assert all(complete.evaluate_expression(check) for check in checks)
    db_only = _templar(deploy_agent_components={"db": {"app": "db"}}, **DATABASE)
    assert all(db_only.evaluate_expression(check) for check in checks)
    for components in (COMPONENTS, {"db": {"app": "db"}}):
        partial = _templar(
            deploy_agent_components=components,
            **{k: v for k, v in DATABASE.items() if k != missing},
        )
        assert not all(partial.evaluate_expression(check) for check in checks)
    without_db_users = _templar(deploy_agent_components={"web": {"app": "web"}})
    assert all(without_db_users.evaluate_expression(check) for check in checks)


SIGN_IN = {
    "deploy_agent_web_origin": "https://factory.dqt.example",
    "deploy_agent_github_client_id": "Iv1.example",
}


def test_the_unit_passes_the_sign_in_settings_to_compose() -> None:
    unit = _render("tbhbdev-deploy.service.j2", **SIGN_IN)
    assert 'Environment="WEB_ORIGIN=https://factory.dqt.example"' in unit
    assert 'Environment="GITHUB_CLIENT_ID=Iv1.example"' in unit
    assert "WEB_ORIGIN" not in _render("tbhbdev-deploy.service.j2")


@pytest.mark.parametrize("missing", sorted(SIGN_IN))
def test_a_bff_web_component_without_sign_in_settings_is_refused(missing: str) -> None:
    checks = _task("Require the sign-in settings for the bff-web component")[
        "ansible.builtin.assert"
    ]["that"]
    complete = _templar(**SIGN_IN)
    assert all(complete.evaluate_expression(check) for check in checks)
    partial = _templar(**{k: v for k, v in SIGN_IN.items() if k != missing})
    assert not all(partial.evaluate_expression(check) for check in checks)
    without_bff = _templar(deploy_agent_components={"api": {"app": "api"}})
    assert all(without_bff.evaluate_expression(check) for check in checks)


def test_the_binary_is_installed_from_the_pinned_release_asset() -> None:
    copy = _task("Install the pinned agent binary")["ansible.builtin.get_url"]
    templar = _templar(**ROLE_DEFAULTS, **ROLE_VARS)
    version = ROLE_DEFAULTS["deploy_agent_version"]
    assert templar.template(trust_as_template(copy["url"])) == (
        "https://github.com/tbhb-dev/tbhbdev/releases/download/"
        f"factory/deploy/v{version}/tbhbdev-deploy_linux_amd64"
    )
    dest = templar.template(trust_as_template(copy["dest"]))
    assert dest == ROLE_VARS["deploy_agent_binary"]
    assert templar.template(trust_as_template(copy["checksum"])) == (
        f"sha256:{ROLE_DEFAULTS['deploy_agent_sha256']}"
    )
    assert len(ROLE_DEFAULTS["deploy_agent_sha256"]) == 64
    assert (copy["owner"], copy["group"], copy["mode"]) == ("root", "root", "0755")
    assert _task("Install the pinned agent binary")["notify"] == (
        "Restart the deploy agent"
    )


def test_the_binary_is_installed_before_the_agent_starts() -> None:
    names = [task["name"] for task in MAIN]
    assert names.index("Install the pinned agent binary") < names.index(
        "Apply the queued restart before the start task"
    )
    handlers = LOADER.load_from_file(
        str(ROLE / "handlers/main.yml"), trusted_as_template=True
    )
    assert [h["name"] for h in handlers] == ["Restart the deploy agent"]
    restart = handlers[0]["ansible.builtin.systemd_service"]
    assert restart["name"] == "{{ deploy_agent_unit }}"


def test_workflows_gets_its_version_check_and_temporal_settings() -> None:
    settings = {
        "deploy_agent_components": {"workflows": {"app": "workflows"}},
        "deploy_agent_workflows_temporal_address": "temporal.example:7233",
        "deploy_agent_secrets": {
            f"workflows_temporal_{kind}": {"content": kind, "owner": "65532"}
            for kind in ("ca", "cert", "key")
        },
    }
    config = json.loads(_render("config.json.j2", **settings))
    assert config["checks"] == {"workflows": "http://127.0.0.1:8080/version"}
    unit = _render("tbhbdev-deploy.service.j2", **settings)
    assert 'Environment="WORKFLOWS_TEMPORAL_ADDRESS=temporal.example:7233"' in unit
    checks = _task("Require the Temporal settings for the workflows component")[
        "ansible.builtin.assert"
    ]["that"]
    complete = _templar(**settings)
    assert all(complete.evaluate_expression(check) for check in checks)
    for missing in ("deploy_agent_workflows_temporal_address", "deploy_agent_secrets"):
        partial = _templar(
            **{key: value for key, value in settings.items() if key != missing}
        )
        assert not all(partial.evaluate_expression(check) for check in checks)


REGISTRY = {
    "deploy_agent_registry": "registry.example.invalid:5000",
    "deploy_agent_registry_username": "puller",
    "deploy_agent_registry_password_ref": "op://vault/registry/password",
    "deploy_agent_lookup_command": "fake-lookup",
}


def test_the_unit_sets_docker_config_when_registry_is_set() -> None:
    unit = _render("tbhbdev-deploy.service.j2", **REGISTRY)
    assert (
        f'Environment="DOCKER_CONFIG={ROLE_VARS["deploy_agent_dir"]}/.docker"' in unit
    )
    assert "DOCKER_CONFIG" not in _render("tbhbdev-deploy.service.j2")


@pytest.mark.parametrize(
    "missing",
    [
        "deploy_agent_registry_username",
        "deploy_agent_registry_password_ref",
        "deploy_agent_lookup_command",
    ],
)
def test_a_registry_without_credentials_is_refused(missing: str) -> None:
    checks = _task("Require the registry credentials when an internal registry is set")[
        "ansible.builtin.assert"
    ]["that"]
    complete = _templar(**REGISTRY)
    assert all(complete.evaluate_expression(check) for check in checks)
    partial = _templar(**{k: v for k, v in REGISTRY.items() if k != missing})
    assert not all(partial.evaluate_expression(check) for check in checks)
    without_registry = _templar()
    assert all(without_registry.evaluate_expression(check) for check in checks)


def test_the_docker_config_is_rendered_from_registry_credentials() -> None:
    task = _task("Write the Docker registry credentials")
    copy = task["ansible.builtin.copy"]
    templar = _templar(**REGISTRY)
    commands = []

    def lookup(_plugin: str, command: str) -> str:
        commands.append(command)
        return "secret:pass"

    environment = jinja2.Environment(
        undefined=jinja2.StrictUndefined, keep_trailing_newline=True
    )
    environment.globals["lookup"] = lookup
    environment.filters["quote"] = shlex.quote
    environment.filters["b64encode"] = lambda s: base64.b64encode(s.encode()).decode()
    environment.filters["to_nice_json"] = lambda v: json.dumps(v, indent=4)
    rendered = json.loads(environment.from_string(copy["content"]).render(**REGISTRY))
    assert rendered == {
        "auths": {
            "registry.example.invalid:5000": {
                "auth": base64.b64encode(b"puller:secret:pass").decode(),
            }
        }
    }
    assert commands == ["fake-lookup op://vault/registry/password"]
    assert templar.template(trust_as_template(copy["dest"])) == (
        f"{ROLE_VARS['deploy_agent_dir']}/.docker/config.json"
    )
    assert (copy["owner"], copy["group"], copy["mode"]) == ("root", "root", "0600")
    assert task["no_log"] is True
    assert task["diff"] is False
    assert task["notify"] == "Restart the deploy agent"
    assert templar.evaluate_expression(task["when"])
    assert not _templar().evaluate_expression(task["when"])
