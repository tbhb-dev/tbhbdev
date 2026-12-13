import json
import os
import re
import shlex
import stat
import subprocess
from pathlib import Path
from typing import Any

import jinja2
import pytest
import yaml
from jinja2.nativetypes import NativeEnvironment

ROOT = next(Path(os.environ["TEST_SRCDIR"]).glob("*/ops"))
APP = ROOT / "apps/registry"
ROLE = ROOT / "ansible/roles/registry"
PROOF = ROOT / "ansible/playbooks/registry-proof.yml"
DEFAULTS = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
HASHES = {"pusher": "$2y$05$pushhash", "puller": "$2y$05$pullhash"}
SECRETS = [*HASHES.values(), "tskey-auth-secret", "dns-token-secret"]
VARS: dict[str, Any] = {
    "ansible_managed": "managed",
    "registry_dir": "/volume1/registry",
    "registry_uid": 65532,
    "registry_zot_image": "ghcr.io/project-zot/zot-linux-amd64@sha256:" + "a" * 64,
    "registry_tailscale_image": "tailscale/tailscale@sha256:" + "b" * 64,
    "registry_lego_image": "goacme/lego@sha256:" + "c" * 64,
    "registry_memory_max": "2G",
    "registry_pids": 512,
    "registry_service": "registry",
    "registry_domain": "registry.example.invalid",
    "registry_acme_email": "ops@example.invalid",
    "registry_push_user": "pusher",
    "registry_pull_users": ["puller"],
    "registry_upstreams": ["https://upstream.example.invalid"],
    "registry_retention_count": 20,
    "registry_retention_pulled_hours": 720,
    "registry_read_only": False,
    "registry_follow_url": "",
    "registry_poll_interval": "1h",
    "registry_password_hashes": HASHES,
    "registry_tailscale_authkey": "tskey-auth-secret",
    "registry_dns_token": "dns-token-secret",
}


def _render(name: str, **overrides: Any) -> str:
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader([APP, ROLE / "templates"]),
        undefined=jinja2.StrictUndefined,
        trim_blocks=True,
        keep_trailing_newline=True,
    )
    return env.get_template(name).render(DEFAULTS | VARS | overrides)


def _config(**overrides: Any) -> dict[str, Any]:
    return json.loads(_render("zot.json.j2", **overrides))


def test_the_config_enables_docker_schema2_manifest_support() -> None:
    assert _config()["http"]["compat"] == ["docker2s2"]


def test_the_config_gives_push_to_one_user_and_read_to_the_pull_users() -> None:
    config = _config()
    rules = config["http"]["accessControl"]["repositories"]
    assert set(rules) == {"tbhb-dev/**", "cache/**"}
    assert rules["cache/**"] == {"anonymousPolicy": ["read"], "defaultPolicy": ["read"]}
    assert rules["tbhb-dev/**"]["defaultPolicy"] == []
    assert rules["tbhb-dev/**"]["policies"] == [
        {"users": ["puller"], "actions": ["read"]},
        {"users": ["pusher"], "actions": ["read", "create", "update", "delete"]},
    ]
    assert "adminPolicy" not in config["http"]["accessControl"]


def test_the_config_keeps_retention_and_the_upstreams() -> None:
    config = _config()
    (policy,) = config["storage"]["retention"]["policies"]
    assert policy["keepTags"] == [
        {"mostRecentlyPushedCount": 20, "pulledWithin": "720h"}
    ]
    (upstream,) = config["extensions"]["sync"]["registries"]
    assert upstream["urls"] == ["https://upstream.example.invalid"]
    assert upstream["onDemand"] is True


def test_public_upstreams_have_separate_cache_prefixes() -> None:
    config = _config(registry_upstreams=DEFAULTS["registry_upstreams"])
    assert {
        upstream["urls"][0]: upstream["content"][0]["destination"]
        for upstream in config["extensions"]["sync"]["registries"]
    } == {
        "https://registry-1.docker.io": "/cache/dockerhub",
        "https://ghcr.io": "/cache/ghcr",
        "https://quay.io": "/cache/quay",
        "https://gcr.io": "/cache/gcr",
    }


def test_the_read_only_mode_polls_another_registry_and_takes_no_push() -> None:
    config = _config(
        registry_read_only=True,
        registry_follow_url="https://primary.example.invalid",
        registry_upstreams=[],
    )
    policies = config["http"]["accessControl"]["repositories"]["tbhb-dev/**"][
        "policies"
    ]
    assert [p["actions"] for p in policies] == [["read"]]
    (follow,) = config["extensions"]["sync"]["registries"]
    assert follow["urls"] == ["https://primary.example.invalid"]
    assert follow["pollInterval"] == "1h"
    assert follow["onDemand"] is False


def test_the_serve_file_forwards_the_service_to_the_registry() -> None:
    serve = json.loads(_render("serve.json.j2"))
    assert serve["services"] == {
        "svc:registry": {"endpoints": {"tcp:443": "tcp://localhost:5000"}}
    }


def test_the_compose_file_pins_digests_and_limits_the_registry() -> None:
    compose = yaml.safe_load(_render("compose.yaml.j2"))
    zot = compose["services"]["zot"]
    assert zot["image"] == VARS["registry_zot_image"]
    assert compose["services"]["tailscale"]["image"] == VARS["registry_tailscale_image"]
    assert zot["network_mode"] == "service:tailscale"
    assert (zot["mem_limit"], zot["pids_limit"]) == ("2g", 512)
    assert zot["cap_drop"] == ["ALL"]
    assert "ports" not in zot
    assert compose["services"]["lego"]["profiles"] == ["cert"]


def test_the_host_reaches_the_registry_on_a_loopback_port_under_its_own_name() -> None:
    compose = yaml.safe_load(_render("compose.yaml.j2", registry_loopback_port=5444))
    # zot shares the sidecar's network, so the sidecar publishes the port, on loopback only.
    assert compose["services"]["tailscale"]["ports"] == ["127.0.0.1:5444:5000"]
    assert json.loads(_render("zot.json.j2"))["http"]["port"] == "5000"
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    (task,) = (t for t in tasks if "/etc/hosts" in str(t))
    hosts = task["ansible.builtin.lineinfile"]
    assert "follow" not in hosts
    env = jinja2.Environment(undefined=jinja2.StrictUndefined)
    env.filters["regex_escape"] = re.escape
    line = env.from_string(hosts["line"]).render(VARS)
    regexp = env.from_string(hosts["regexp"]).render(VARS)
    assert line.split()[:2] == ["127.0.0.1", "registry.example.invalid"]
    # A line that maps the name elsewhere is replaced; other names are left alone.
    assert re.search(regexp, "100.64.0.9\tregistry.example.invalid\n")
    assert re.search(regexp, "100.64.0.9 registry.example.invalid")
    assert not re.search(regexp, "100.64.0.9 other-registry.example.invalid")
    assert not re.search(regexp, "100.64.0.9 registry.example.invalid.test")
    assert not re.search(regexp, "127.0.0.1 localhost")


def test_lego_uses_the_v5_cli_with_a_separate_data_mount() -> None:
    lego = yaml.safe_load(_render("compose.yaml.j2"))["services"]["lego"]
    mounts = [volume.split(":") for volume in lego["volumes"]]
    assert all(target != "/lego" for _, target, *_ in mounts)
    (data_path,) = (
        target
        for source, target, *_ in mounts
        if source == f"{VARS['registry_dir']}/lego"
    )
    command = lego["command"][0]
    (invocation,) = (
        line
        for line in command.replace("\\\n", "").splitlines()
        if line.startswith("/lego ")
    )
    assert shlex.split(invocation) == [
        "/lego",
        "run",
        "--path",
        data_path,
        "--accept-tos",
        "--email",
        VARS["registry_acme_email"],
        "--dns",
        "cloudflare",
        "--domains",
        VARS["registry_domain"],
        "--renew-days",
        "30",
    ]
    assert (
        f"crt={data_path}/certificates/{VARS['registry_domain']}"
        in command.splitlines()
    )


def test_no_rendered_file_but_the_htpasswd_holds_a_secret() -> None:
    for name in (
        "compose.yaml.j2",
        "zot.json.j2",
        "serve.json.j2",
        "renew.sh.j2",
        "registry-renew.service.j2",
        "registry-renew.timer.j2",
    ):
        text = _render(name)
        assert [s for s in SECRETS if s in text] == [], name
    assert _render("htpasswd.j2") == "pusher:$2y$05$pushhash\npuller:$2y$05$pullhash\n"


def test_the_tasks_write_secret_files_privately_and_hide_them() -> None:
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    hidden = [t for t in tasks if "no_log" in t]
    assert len(hidden) == 2
    for task in hidden:
        module = task.get("ansible.builtin.copy") or task["ansible.builtin.template"]
        assert task["no_log"] is True
        assert module["mode"] == "0600"


def test_the_renewal_units_render_the_script_and_weekly_schedule() -> None:
    service = _render("registry-renew.service.j2", registry_dir="/volume1/my registry")
    assert "Type=oneshot\n" in service
    assert 'ExecStart="/volume1/my registry/renew.sh"\n' in service

    default_timer = _render("registry-renew.timer.j2")
    assert "OnCalendar=Sun *-*-* 03:00:00\n" in default_timer
    assert "WantedBy=timers.target\n" in default_timer
    override_timer = _render(
        "registry-renew.timer.j2", registry_renew_weekday="6", registry_renew_hour="23"
    )
    assert "OnCalendar=Sat *-*-* 23:00:00\n" in override_timer


def _proof_tasks() -> list[dict[str, Any]]:
    (play,) = yaml.safe_load(PROOF.read_text())
    assert play["hosts"] == "registry"
    tasks: list[dict[str, Any]] = []
    for task in play["tasks"]:
        tasks += task.get("block", [task])
    return tasks


def test_the_proof_play_keeps_the_push_password_out_of_its_output() -> None:
    tasks = _proof_tasks()
    users = [t for t in tasks if "registry_push_password" in yaml.safe_dump(t)]
    # The assert names the variable but never prints its value; the login hides it.
    assert [t["name"] for t in users] == [
        "Require the proof inputs",
        "Log in as the push user",
        "Read the tags the registry already holds for each cache image",
    ]
    (listing,) = (t for t in users if "ansible.builtin.uri" in t)
    assert listing["no_log"] is True
    (login,) = (t for t in users if "ansible.builtin.command" in t)
    assert login["no_log"] is True
    assert login["ansible.builtin.command"]["stdin"] == "{{ registry_push_password }}"
    assert "registry_push_password" not in str(login["ansible.builtin.command"]["argv"])
    assert "registry_password_hashes" not in PROOF.read_text()
    (report,) = (t for t in tasks if "ansible.builtin.debug" in t)
    msg = report["ansible.builtin.debug"]["msg"]
    assert msg == "registry proof ok {{ registry_proof_digest }}"


def test_the_proof_play_skips_check_mode_and_rejects_a_stored_cache_image() -> None:
    (play,) = yaml.safe_load(PROOF.read_text())
    stop = play["tasks"][1]
    assert stop["name"] == "Stop before pushing in check mode"
    assert stop["ansible.builtin.meta"] == "end_play"
    assert stop["when"] == "ansible_check_mode"
    names = [t["name"] for t in _proof_tasks()]
    assert names.index("Require each cache image to be new to the registry") < (
        names.index("Pull one image through each cache")
    )


def test_the_proof_play_pulls_by_digest_and_through_each_cache() -> None:
    tasks = {t["name"]: t for t in _proof_tasks()}
    pull = tasks["Pull the proof image back by digest"]["ansible.builtin.command"][
        "argv"
    ]
    assert pull[-1] == "{{ registry_proof_repository }}@{{ registry_proof_digest }}"
    cache = tasks["Pull one image through each cache"]
    assert cache["loop"] == "{{ registry_proof_upstreams }}"
    assert (
        "default([])"
        in yaml.safe_load(PROOF.read_text())[0]["vars"]["registry_proof_upstreams"]
    )
    digest = tasks["Read the pushed digest"]["ansible.builtin.set_fact"][
        "registry_proof_digest"
    ]
    env = jinja2.Environment(undefined=jinja2.StrictUndefined)
    env.filters["regex_findall"] = lambda text, pattern: re.findall(pattern, text)
    pushed = "sha256:" + "a" * 64
    assert (
        env.from_string(digest).render(
            registry_proof_push={"stdout": f"proof: digest: {pushed} size: 123"}
        )
        == pushed
    )


@pytest.mark.parametrize(
    ("buildx_rc", "buildkit", "flags"),
    [(0, 1, ["--provenance=false", "--sbom=false"]), (1, 0, [])],
)
def test_the_proof_play_builds_a_layer_without_attestations(
    buildx_rc: int, buildkit: int, flags: list[str]
) -> None:
    tasks = {t["name"]: t for t in _proof_tasks()}
    probe = tasks["Detect Docker Buildx"]
    assert probe["ansible.builtin.command"]["argv"][-2:] == ["buildx", "version"]
    assert probe["failed_when"] is False

    build = tasks["Build the proof image"]
    env = NativeEnvironment(undefined=jinja2.StrictUndefined)
    variables = {
        probe["register"]: {"rc": buildx_rc},
        "registry_proof_config": {"path": "/tmp/config"},
        "registry_proof_repository": "registry.example.invalid/proof",
        "registry_proof_context": "/tmp/config/context",
    }
    assert env.from_string(build["ansible.builtin.command"]["argv"]).render(
        variables
    ) == [
        "docker",
        "--config",
        "/tmp/config",
        "build",
        *flags,
        "--tag",
        "registry.example.invalid/proof:proof",
        "/tmp/config/context",
    ]
    assert (
        env.from_string(build["environment"]["DOCKER_BUILDKIT"]).render(variables)
        == buildkit
    )

    files = {
        item["name"]: item["content"]
        for item in tasks["Write the proof build files"]["loop"]
    }
    assert "COPY proof /proof" in files["Dockerfile"].splitlines()
    assert files["proof"] == "registry-proof\n"


def _renew(tmp_path: Path, *, issued: str) -> list[str]:
    tls = tmp_path / "tls"
    tls.mkdir()
    (tls / "tls.crt").write_text("old\n")
    docker = tmp_path / "docker"
    docker.write_text(
        '#!/bin/sh\necho "$@" >> calls\n'
        f'case "$*" in *run*) echo {issued} > tls/tls.crt ;; esac\n'
    )
    docker.chmod(docker.stat().st_mode | stat.S_IXUSR)
    script = tmp_path / "renew.sh"
    script.write_text(_render("renew.sh.j2", registry_dir=str(tmp_path)))
    subprocess.run(
        ["/bin/sh", script],
        env={"PATH": f"{tmp_path}:/usr/bin:/bin"},
        cwd=tmp_path,
        check=True,
    )
    return (tmp_path / "calls").read_text().splitlines()


def test_the_renewal_restarts_the_registry_only_when_the_certificate_changed(
    tmp_path: Path,
) -> None:
    assert _renew(tmp_path, issued="new") == [
        "compose --profile cert run --rm lego",
        "compose restart zot",
    ]
    again = tmp_path / "again"
    again.mkdir()
    assert _renew(again, issued="old") == ["compose --profile cert run --rm lego"]


def test_the_proof_play_reaches_the_registry_through_the_loopback_endpoint() -> None:
    (play,) = yaml.safe_load(PROOF.read_text())
    endpoint = play["vars"]["registry_proof_endpoint"]
    assert endpoint.startswith("{{ registry_domain }}:")
    # The play does not load the role defaults, so its fallback port has to match.
    assert f"default({DEFAULTS['registry_loopback_port']})" in endpoint
    # Every request names the endpoint; none reaches registry_domain on port 443.
    requests = [
        t
        for t in _proof_tasks()
        if "ansible.builtin.command" in t or "ansible.builtin.uri" in t
    ]
    body = yaml.safe_dump(requests) + play["vars"]["registry_proof_repository"]
    assert "registry_domain" not in body
    assert body.count("registry_proof_endpoint") >= 4


def _login_failure(stderr: str) -> str:
    (play,) = yaml.safe_load(PROOF.read_text())
    (check,) = (
        t for t in _proof_tasks() if t["name"] == "Require the login to succeed"
    )
    env = jinja2.Environment(undefined=jinja2.StrictUndefined)
    env.filters["regex_search"] = lambda text, pattern: (
        m.group(0) if (m := re.search(pattern, text)) else None
    )
    login = {"rc": 1, "stderr": stderr}
    context = (
        {"registry_domain": "registry.example.invalid", "registry_loopback_port": 5443}
        | {"registry_proof_login": login}
        | {
            k: v
            for k, v in play["vars"].items()
            if k.startswith("registry_proof_login")
        }
    )
    # Render the vars the way Ansible does: each one is a template of the others.
    for _ in range(3):
        for key in (
            "registry_proof_endpoint",
            "registry_proof_login_cause_pattern",
            "registry_proof_login_cause",
        ):
            context[key] = env.from_string(play["vars"][key]).render(context)
    return env.from_string(check["ansible.builtin.assert"]["fail_msg"]).render(context)


def test_a_failed_login_names_the_cause_and_never_the_password() -> None:
    (login,) = (t for t in _proof_tasks() if t["name"] == "Log in as the push user")
    assert login["no_log"] is True
    assert login["failed_when"] is False
    assert login["register"] == "registry_proof_login"
    secret = "hunter2-secret"
    resolver = (
        'Error response from daemon: Get "https://registry.example.invalid:5443/v2/": '
        f"dial tcp: lookup registry.example.invalid on 1.1.1.1:53: no such host\n{secret}"
    )
    message = _login_failure(resolver)
    assert message == (
        "docker login to registry.example.invalid:5443 failed (exit 1): "
        "lookup registry.example.invalid on 1.1.1.1:53: no such host"
    )
    status = _login_failure(
        "Error response from daemon: login attempt to https://x/v2/ failed with "
        f"status: 401 Unauthorized\n{secret}"
    )
    assert status.endswith("(exit 1): status: 401")
    refused = _login_failure(
        "Error response from daemon: Get https://x/v2/: dial tcp 127.0.0.1:5443: "
        f"connect: connection refused\n{secret}"
    )
    assert refused.endswith("dial tcp 127.0.0.1:5443: connect: connection refused")
    unknown = _login_failure(f"something unexpected {secret}")
    assert "no known cause" in unknown
    assert all(secret not in m for m in (message, status, refused, unknown))
