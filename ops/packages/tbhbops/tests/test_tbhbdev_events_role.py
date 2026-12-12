"""Keep the events role hardened, off by default, and pinned by digest."""

from pathlib import Path

import pytest
import yaml
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar, trust_as_template

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
ROLE = ANSIBLE / "roles" / "tbhbdev_events"
LOADER = DataLoader()
ROLE_VARS = LOADER.load_from_file(str(ROLE / "vars/main.yml"), trusted_as_template=True)
ROLE_DEFAULTS = LOADER.load_from_file(
    str(ROLE / "defaults/main.yml"), trusted_as_template=True
)
MAIN = LOADER.load_from_file(str(ROLE / "tasks/main.yml"), trusted_as_template=True)
DIGEST = "@sha256:" + "a" * 64
IMAGE = "registry.example/events" + DIGEST


def _compose(**overrides: object) -> dict:
    variables = {
        "ansible_managed": "managed",
        "tbhbdev_events_image": IMAGE,
        **ROLE_DEFAULTS,
        **ROLE_VARS,
        **overrides,
    }
    text = (ROLE / "templates/compose.yaml.j2").read_text()
    rendered = Templar(loader=LOADER, variables=variables).template(
        trust_as_template(text)
    )
    return yaml.safe_load(str(rendered))


def test_the_container_has_a_read_only_root_and_no_capabilities() -> None:
    events = _compose()["services"]["events"]
    assert events["read_only"] is True
    assert events["user"] == "65532:65532"
    assert events["cap_drop"] == ["ALL"]
    assert events["security_opt"] == ["no-new-privileges:true"]
    assert events["logging"] == {
        "driver": "journald",
        "options": {"tag": "tbhbdev-events"},
    }
    assert "volumes" not in events
    assert "volumes" not in _compose()


def test_the_skeleton_deploys_with_health_only() -> None:
    compose = _compose()
    events = compose["services"]["events"]
    assert list(compose["services"]) == ["events"]
    assert not {"ports", "secrets", "environment"} & events.keys()
    assert "secrets" not in compose
    assert events["healthcheck"]["test"] == ["CMD", "/tbhbdev-events", "healthcheck"]


def test_the_listener_serves_only_the_grafana_and_tbhb_routes() -> None:
    events = _compose(tbhbdev_events_tailscale_bind="100.64.0.1")["services"]["events"]
    assert events["ports"] == ["100.64.0.1:8081:8081/tcp"]
    assert events["environment"] == {"TBHBDEV_EVENTS_TAILSCALE_ROUTES": "grafana,tbhb"}


def test_the_tunnel_token_is_a_read_only_file_secret() -> None:
    compose = _compose(
        tbhbdev_events_tunnel_image="tunnel.example/cloudflared" + DIGEST,
        tbhbdev_events_tunnel_token_file="/etc/events/tunnel_token",
    )
    assert compose["secrets"] == {
        "tunnel_token": {"file": "/etc/events/tunnel_token"},
    }
    tunnel = compose["services"]["tunnel"]
    assert tunnel["read_only"] is True
    assert tunnel["cap_drop"] == ["ALL"]
    assert tunnel["depends_on"] == {"events": {"condition": "service_healthy"}}


@pytest.mark.parametrize(
    ("image", "tunnel", "token", "accepted"),
    [
        (IMAGE, "", "", True),
        ("registry.example/events:1.0", "", "", False),
        (IMAGE, "tunnel.example/cloudflared" + DIGEST, "/t", True),
        (IMAGE, "tunnel.example/cloudflared" + DIGEST, "", False),
        (IMAGE, "tunnel.example/cloudflared:latest", "/t", False),
    ],
)
def test_images_need_a_digest_and_the_tunnel_needs_its_token(
    image: str, tunnel: str, token: str, accepted: bool
) -> None:
    variables = {
        "tbhbdev_events_image": image,
        "tbhbdev_events_tunnel_image": tunnel,
        "tbhbdev_events_tunnel_token_file": token,
    }
    templar = Templar(loader=LOADER, variables=variables)
    checks = MAIN[0]["ansible.builtin.assert"]["that"]
    assert all(templar.evaluate_expression(check) for check in checks) is accepted


def test_the_playbook_targets_the_events_group() -> None:
    plays = yaml.safe_load((ANSIBLE / "playbooks/tbhbdev-events.yml").read_text())
    assert plays[0]["hosts"] == "tbhbdev_events"


def test_the_health_check_ends_with_the_proof_line() -> None:
    names = [task["name"] for task in MAIN]
    health = names.index("Require the container to report healthy")
    assert names[health + 1 :] == ["Print the proof line"]
    proof = MAIN[-1]["ansible.builtin.debug"]
    assert proof["msg"] == "proof: {{ tbhbdev_events_container_name }} healthy"
    assert MAIN[-1]["when"] == "not ansible_check_mode"
