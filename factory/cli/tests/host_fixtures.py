"""Fixture that combines the shared host-launch fixtures."""

import pytest


@pytest.fixture
def host_run(
    empty_bazel_listing: object,
    fake_secrets: None,
    portable_run_protocol: None,
    stub_push: None,
) -> None:
    """Isolate host commands and check portable run-file spelling."""
    del empty_bazel_listing, fake_secrets, portable_run_protocol, stub_push
