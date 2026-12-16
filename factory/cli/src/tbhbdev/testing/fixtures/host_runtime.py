# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Patch wiring for the fake HostRuntime in run-host tests."""

from typing import TYPE_CHECKING

from tbhbdev.agent import credentials, process_group
from tbhbdev.agent.run_host import auth as host_auth
from tbhbdev.agent.run_host import harness as host_harness

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tbhbdev.testing.fakes.host_runtime import HostRuntime


def install_host_runtime(runtime: HostRuntime, mocker: MockerFixture) -> HostRuntime:
    """Bind HostRuntime handlers onto the run-host process and auth boundaries."""
    for target, name, handler in (
        (process_group, "prepare", runtime.prepare),
        (host_harness, "run_harness", runtime.harness),
        (credentials, "signing_agent", runtime.sign),
        (credentials, "auth_write_back", runtime.write_back),
        (host_auth, "stop_agent", runtime.stop),
        (runtime.run.files, "write", runtime.write),
    ):
        mocker.patch.object(target, name, autospec=True, side_effect=handler)
    return runtime
