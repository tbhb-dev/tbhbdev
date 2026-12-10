"""Pure Docker result classifiers and engine checks for observability validation."""

import pytest

from tbhbops.o11y import validate as v


@pytest.mark.parametrize("component", ["loki", "tempo", "mimir", "alloy"])
@pytest.mark.parametrize("code", [125, 126, 127, 137, -9])
def test_no_rejection_without_run(component: str, code: int) -> None:
    assert (
        v.rejection(component, code, v.REJECTIONS[component])
        == f"the validator did not run on the invalid fixture (exit {code})"
    )


@pytest.mark.parametrize("component", ["loki", "tempo", "mimir", "alloy"])
def test_rejection(component: str) -> None:
    assert (
        v.rejection(component, 0, "") == "no coverage, the invalid fixture was accepted"
    )
    assert (
        v.rejection(component, 1, "")
        == "the invalid fixture failed without naming what is broken in it"
    )
    assert (
        v.rejection(
            component, 1, "before\n" + v.REJECTIONS[component] + " or is out of scope\n"
        )
        is None
    )


def diagnostic(component: str = "otelcol.processor.deltatocumulative") -> str:
    return (
        f'Error: /etc/alloy/config.alloy:1:1: component "{component}" '
        'is at stability level "experimental", which is below the minimum '
        'allowed stability level "generally-available". '
        'Use --stability.level command-line flag to enable "experimental" features\n'
    )


def test_stability() -> None:
    good = diagnostic() + "\n1 | example\nError: validation failed\n"
    assert v.stability(1, good, "flag") is None
    assert v.stability(1, good + diagnostic(), "flag") is None
    assert (
        v.stability(0, "", "flag")
        == "config.alloy passes at the default stability level, so flag is not needed"
    )
    assert (
        v.stability(137, good, "flag")
        == "the check at the default stability level did not run (exit 137)"
    )
    other = (
        "config.alloy uses a component below generally "
        "available other than "
        "otelcol.processor.deltatocumulative"
    )
    assert v.stability(1, good + diagnostic("otelcol.exporter.debug"), "flag") == other
    assert v.stability(1, "Error: validation failed\n", "flag") == other
    unknown = (
        "Alloy's output at the default stability level holds an "
        "error this check doesn't recognize"
    )
    assert v.stability(1, diagnostic(), "flag") == unknown
    assert (
        v.stability(
            1,
            good
            + (
                "Error: /etc/alloy/config.alloy:9:1: component "
                '"otelcol.exporter.debug" is at stability level '
                '"experimental"\n'
            ),
            "flag",
        )
        == unknown
    )


def test_environment() -> None:
    allowed = {
        key: key
        for key in ("PATH", "HOME", "TMPDIR", "DOCKER_CONFIG", "DOCKER_CONTEXT")
    }
    dropped = dict.fromkeys(
        (
            "O11Y_BIND_ADDR",
            "O11Y_S3_ENV_FILE",
            "O11Y_DATA_DIR",
            "O11Y_GRAFANA_PORT",
            "COMPOSE_PROFILES",
            "COMPOSE_FILE",
            "DOCKER_HOST",
            "DOCKER_API_VERSION",
            "O11Y_COMPOSE",
            "O11Y_SMOKE_LEAK",
            "O11Y_SMOKE_STOP_AFTER",
        ),
        "sentinel",
    )
    assert v.docker_environment(allowed | dropped) == allowed
    assert v.docker_environment({}) == {}


@pytest.mark.parametrize(
    ("minimum", "expected"),
    [
        ("1.40", None),
        ("1.43", None),
        ("1.44", "1.44"),
        ("1.45\n", "1.45"),
        ("2.0", "2.0"),
        ("", None),
        ("bad", None),
    ],
)
def test_api(minimum: str, expected: str | None) -> None:
    assert v.api_version(minimum) == expected


@pytest.mark.parametrize(
    ("linux", "path"),
    [
        (True, "/var/run/docker.sock"),
        (True, "/run/docker.sock"),
        (False, "/var/run/docker.sock"),
        (False, "/home/operator/.docker/run/docker.sock"),
    ],
)
def test_local_context(linux: bool, path: str) -> None:
    for context in ("default", "desktop-linux\n"):
        assert v.local_context(
            context, "unix://" + path, "/home/operator", linux=linux, socket=True
        )
    assert not v.local_context(
        "remote", "unix://" + path, "/home/operator", linux=linux, socket=True
    )
    assert not v.local_context(
        "default", "unix://" + path, "/home/operator", linux=linux, socket=False
    )
    assert not v.local_context(
        "default", "tcp://localhost:2375", "/home/operator", linux=linux, socket=True
    )


def test_identity() -> None:
    assert v.local_identity("host|Ubuntu\n", "host", linux=True)
    assert not v.local_identity("other|Ubuntu", "host", linux=True)
    assert v.local_identity("docker-desktop|Docker Desktop\n", "host", linux=False)
    assert not v.local_identity("host|Docker Desktop", "host", linux=False)
    assert not v.local_identity("docker-desktop|other", "host", linux=False)
    assert v.local_identity("host|Ubuntu|extra", "host", linux=True)


def test_local_context_without_home() -> None:
    assert v.local_context(
        "default", "unix:///var/run/docker.sock", None, linux=False, socket=True
    )
    assert not v.local_context(
        "default", "unix:///.docker/run/docker.sock", None, linux=False, socket=True
    )
    assert not v.local_context(
        "default", "unix:///run/docker.sock", "/operator", linux=False, socket=True
    )
    assert not v.local_context(
        "default",
        "unix:///operator/.docker/run/docker.sock",
        "/operator",
        linux=True,
        socket=True,
    )


def test_classifier_boundary() -> None:
    assert v.rejection("alloy", 124, v.REJECTIONS["alloy"]) is None
    assert v.stability(2, diagnostic() + "Error: validation failed\n", "flag") == (
        "the check at the default stability level did not run (exit 2)"
    )


@pytest.mark.parametrize(
    (
        "named",
        "context",
        "endpoint",
        "socket",
        "containers",
        "volumes",
        "networks",
        "expected",
    ),
    [
        (
            "tcp://engine:2375",
            "default",
            "tcp://engine:2375",
            True,
            [],
            [],
            [],
            "the dedicated engine must name an absolute Unix socket",
        ),
        (
            "ssh://engine",
            "default",
            "ssh://engine",
            True,
            [],
            [],
            [],
            "the dedicated engine must name an absolute Unix socket",
        ),
        (
            "unix://relative.sock",
            "default",
            "unix://relative.sock",
            True,
            [],
            [],
            [],
            "the dedicated engine must name an absolute Unix socket",
        ),
        (
            "unix:///run/dind/docker.sock",
            "desktop-linux",
            "unix:///run/dind/docker.sock",
            True,
            [],
            [],
            [],
            "the dedicated engine requires the default Docker context",
        ),
        (
            "unix:///run/dind/docker.sock",
            "default\n",
            "unix:///run/dind/docker.sock",
            True,
            [],
            [],
            [],
            "the dedicated engine requires the default Docker context",
        ),
        (
            "unix:///run/dind/docker.sock",
            "default",
            "unix:///other.sock",
            True,
            [],
            [],
            [],
            "the Docker endpoint does not match the dedicated engine",
        ),
        (
            "unix:///run/dind/docker.sock",
            "default",
            "unix:///run/dind/docker.sock",
            False,
            [],
            [],
            [],
            "the dedicated engine endpoint is not a socket",
        ),
        (
            "unix:///run/dind/docker.sock",
            "default",
            "unix:///run/dind/docker.sock",
            True,
            ["stopped-container"],
            [],
            [],
            "the dedicated engine already holds containers",
        ),
        (
            "unix:///run/dind/docker.sock",
            "default",
            "unix:///run/dind/docker.sock",
            True,
            [],
            ["orphan-volume"],
            [],
            "the dedicated engine already holds volumes",
        ),
        (
            "unix:///run/dind/docker.sock",
            "default",
            "unix:///run/dind/docker.sock",
            True,
            [],
            [],
            ["bridge", "custom"],
            "the dedicated engine already holds custom networks",
        ),
        (
            "unix:///run/dind/docker.sock",
            "default",
            "  unix:///run/dind/docker.sock\n",
            True,
            [],
            [],
            ["bridge", "host", "none"],
            None,
        ),
        (
            "unix:///run/dind/docker.sock",
            "default",
            "unix:///run/dind/docker.sock",
            True,
            [],
            [],
            [],
            None,
        ),
    ],
)
def test_dedicated_engine(  # decision table columns
    named: str,
    context: str,
    endpoint: str,
    socket: bool,
    containers: list[str],
    volumes: list[str],
    networks: list[str],
    expected: str | None,
) -> None:
    assert (
        v.dedicated_engine(
            named,
            context,
            endpoint,
            socket=socket,
            containers=containers,
            volumes=volumes,
            networks=networks,
        )
        == expected
    )
