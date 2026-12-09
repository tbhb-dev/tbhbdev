"""Check the preparation record's handling of authentication data."""

import sys

from tbhbdev.agent.credentials import Delivery
from tbhbdev.agent.run_host.state import Prepared
from tbhbdev.testing.builders.agent_example import paths


def test_prepared_auth_is_omitted_from_the_representation() -> None:
    before = "example-auth-before-launch"
    prepared = Prepared(paths("agent"), Delivery({}, None, None), before)
    assert prepared.auth_before == before
    assert before not in repr(prepared)


def test_collecting_this_module_leaves_the_ssh_transport_unloaded() -> None:
    assert "tbhbdev.agent.transport" not in sys.modules
