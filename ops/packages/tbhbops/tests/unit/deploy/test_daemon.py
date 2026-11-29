"""Test Docker capability and ownership checks."""

import json
from unittest.mock import Mock, call

import pytest
from tbhbops.deploy import daemon
from tbhbops.deploy.protocol import Json, RefusalError

from ...deploy_fakes import FakeCommand

SERVICE = "o11y"


def test_capabilities_names_the_service_requiring_the_limit() -> None:
    fake = FakeCommand()
    info = json.loads(fake.info)
    info["SwapLimit"] = False
    fake.info = json.dumps(info).encode()
    candidate: Json = {
        "services": {
            "web": {"pids_limit": 10, "mem_limit": 1024},
            "worker": {"memswap_limit": 2048},
        }
    }
    with pytest.raises(
        RefusalError, match=r"^daemon cannot enforce SwapLimit for service worker$"
    ):
        daemon.capabilities(fake, candidate)


def test_capabilities_requires_only_limits_present_in_services() -> None:
    fake = FakeCommand()
    fake.info = (
        b'{"Driver":"overlayfs","ServerVersion":"29.9.3",'
        b'"PidsLimit":false,"MemoryLimit":false,"SwapLimit":false}'
    )
    daemon.capabilities(fake, {"services": {"web": {}}})


def test_resource_ownership() -> None:
    candidate: Json = {
        "networks": {"default": {"name": "o11y_default"}},
        "volumes": {"cache": {"name": "o11y_cache"}},
    }
    fake = FakeCommand()
    daemon.ownership(fake, SERVICE, candidate)
    fake.names = b"o11y_default\no11y_cache\n"
    fake.resources = [{"Labels": {"com.docker.compose.project": "o11y"}}]
    daemon.ownership(fake, SERVICE, candidate)
    fake.resources = [{"Labels": {"com.docker.compose.project": "foreign"}}]
    with pytest.raises(RefusalError, match=r"^foreign resource ownership$"):
        daemon.ownership(fake, SERVICE, candidate)
    fake.resources = []
    with pytest.raises(RefusalError, match=r"^resource inspect type$"):
        daemon.ownership(fake, SERVICE, candidate)


def test_resource_ownership_exact_queries() -> None:
    candidate: Json = {
        "networks": {"a": {"name": "o11y_a"}},
        "volumes": {"b": {"name": "o11y_b"}},
    }
    command = Mock(
        side_effect=[
            b"o11y_a\n",
            b'[{"Labels":{"com.docker.compose.project":"o11y"}}]',
            b"o11y_b\n",
            b'[{"Labels":{"com.docker.compose.project":"o11y"}}]',
        ]
    )
    daemon.ownership(command, SERVICE, candidate)
    assert command.call_args_list == [
        call(["/usr/bin/docker", "network", "ls", "--format", "{{.Name}}"]),
        call(["/usr/bin/docker", "network", "inspect", "o11y_a"]),
        call(["/usr/bin/docker", "volume", "ls", "--format", "{{.Name}}"]),
        call(["/usr/bin/docker", "volume", "inspect", "o11y_b"]),
    ]


def test_resource_listing_continues_after_an_absent_resource() -> None:
    candidate: Json = {
        "networks": {
            "absent": {"name": "o11y_absent"},
            "present": {"name": "o11y_present"},
        }
    }
    command = Mock(
        side_effect=[
            b"o11y_present\n",
            b"o11y_present\n",
            b'[{"Labels":{"com.docker.compose.project":"o11y"}}]',
        ]
    )
    daemon.ownership(command, SERVICE, candidate)
    assert command.call_args_list == [
        call(["/usr/bin/docker", "network", "ls", "--format", "{{.Name}}"]),
        call(["/usr/bin/docker", "network", "ls", "--format", "{{.Name}}"]),
        call(["/usr/bin/docker", "network", "inspect", "o11y_present"]),
    ]


def test_resource_without_labels_is_foreign() -> None:
    command = Mock(side_effect=[b"o11y_a", b"[{}]"])
    with pytest.raises(RefusalError, match=r"^foreign resource ownership$"):
        daemon.ownership(command, SERVICE, {"networks": {"a": {"name": "o11y_a"}}})
