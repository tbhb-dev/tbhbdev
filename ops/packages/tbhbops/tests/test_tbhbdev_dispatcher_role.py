"""Keep the dispatcher role hardened, off by default, and pinned by digest."""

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
ROLE = ANSIBLE / "roles" / "tbhbdev_dispatcher"
LOADER = DataLoader()
ROLE_VARS = LOADER.load_from_file(str(ROLE / "vars/main.yml"), trusted_as_template=True)
ROLE_DEFAULTS = LOADER.load_from_file(
    str(ROLE / "defaults/main.yml"), trusted_as_template=True
)
MAIN = LOADER.load_from_file(str(ROLE / "tasks/main.yml"), trusted_as_template=True)
DIGEST = "@sha256:" + "a" * 64
IMAGE = "registry.example/dispatcher" + DIGEST


def _compose(**overrides: object) -> dict:
    variables = {
        "ansible_managed": "managed",
        "tbhbdev_dispatcher_image": IMAGE,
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
    dispatcher = _compose()["services"]["dispatcher"]
    assert dispatcher["read_only"] is True
    assert dispatcher["user"] == "65532:65532"
    assert dispatcher["cap_drop"] == ["ALL"]
    assert dispatcher["security_opt"] == ["no-new-privileges:true"]
    assert dispatcher["logging"] == {
        "driver": "journald",
        "options": {"tag": "tbhbdev-dispatcher"},
    }
    assert "volumes" not in dispatcher
    assert "volumes" not in _compose()


def test_the_container_publishes_no_port() -> None:
    compose = _compose(
        tbhbdev_dispatcher_nats_creds_file="/etc/dispatcher/nats.creds",
        tbhbdev_dispatcher_temporal_cert_file="/etc/dispatcher/temporal.crt",
        tbhbdev_dispatcher_temporal_key_file="/etc/dispatcher/temporal.key",
    )
    assert "ports" not in compose["services"]["dispatcher"]
    assert "ports" not in _compose()["services"]["dispatcher"]


def test_the_skeleton_deploys_with_health_only() -> None:
    compose = _compose()
    dispatcher = compose["services"]["dispatcher"]
    assert list(compose["services"]) == ["dispatcher"]
    assert not {"secrets", "environment"} & dispatcher.keys()
    assert "secrets" not in compose
    assert dispatcher["healthcheck"]["test"] == [
        "CMD",
        "/tbhbdev-dispatcher",
        "healthcheck",
    ]


def test_the_credentials_are_read_only_file_secrets() -> None:
    compose = _compose(
        tbhbdev_dispatcher_nats_creds_file="/etc/dispatcher/nats.creds",
        tbhbdev_dispatcher_temporal_cert_file="/etc/dispatcher/temporal.crt",
        tbhbdev_dispatcher_temporal_key_file="/etc/dispatcher/temporal.key",
    )
    assert compose["secrets"] == {
        "nats_creds": {"file": "/etc/dispatcher/nats.creds"},
        "temporal_cert": {"file": "/etc/dispatcher/temporal.crt"},
        "temporal_key": {"file": "/etc/dispatcher/temporal.key"},
    }
    assert compose["services"]["dispatcher"]["secrets"] == [
        "nats_creds",
        "temporal_cert",
        "temporal_key",
    ]


@pytest.mark.parametrize(
    ("image", "cert", "key", "accepted"),
    [
        (IMAGE, "", "", True),
        ("registry.example/dispatcher:1.0", "", "", False),
        (IMAGE, "/c", "/k", True),
        (IMAGE, "/c", "", False),
        (IMAGE, "", "/k", False),
    ],
)
def test_the_image_needs_a_digest_and_the_temporal_pair_comes_whole(
    image: str, cert: str, key: str, accepted: bool
) -> None:
    variables = {
        "tbhbdev_dispatcher_image": image,
        "tbhbdev_dispatcher_temporal_cert_file": cert,
        "tbhbdev_dispatcher_temporal_key_file": key,
    }
    templar = Templar(loader=LOADER, variables=variables)
    checks = MAIN[0]["ansible.builtin.assert"]["that"]
    assert all(templar.evaluate_expression(check) for check in checks) is accepted


def test_the_playbook_targets_the_dispatcher_group() -> None:
    plays = yaml.safe_load((ANSIBLE / "playbooks/tbhbdev-dispatcher.yml").read_text())
    assert plays[0]["hosts"] == "tbhbdev_dispatcher"


def test_the_health_check_ends_with_the_proof_line() -> None:
    names = [task["name"] for task in MAIN]
    health = names.index("Require the container to report healthy")
    assert names[health + 1 :] == ["Print the proof line"]
    proof = MAIN[-1]["ansible.builtin.debug"]
    assert proof["msg"] == "proof: {{ tbhbdev_dispatcher_container_name }} healthy"
    assert MAIN[-1]["when"] == "not ansible_check_mode"
