"""Tests for the `o11y render` command and release rendering contracts."""

import argparse
import hashlib
import io
import json
import re
import shutil
import stat
from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from tbhbops.o11y import render as model
from tbhbops.o11y import validate as model_validate
from tbhbops_cli import cli
from tbhbops_cli.o11y import filesystem
from tbhbops_cli.o11y import render as command
from tbhbops_cli.testing.o11y_fixture import SOURCE, Fake, render_fixture, world

OUTPUT = Path("/output")
RENDER_ENV = {
    "O11Y_DATA_DIR": "/srv/data",
    "O11Y_GRAFANA_ROOT_URL": "https://grafana.example.invalid/",
    "O11Y_GRAFANA_OWNER_LOGIN": "owner@example.invalid",
}
RENDER_MAIL = {
    "O11Y_ALERT_EMAIL_TO": "recipient@example.invalid",
    "O11Y_ALERT_SMTP_HOST": "relay.example.invalid",
    "O11Y_ALERT_SMTP_PORT": "587",
    "O11Y_ALERT_SMTP_USER": "mailer@example.invalid",
    "O11Y_ALERT_SMTP_FROM": "sender@example.invalid",
}


def render_run(
    fs: filesystem.Filesystem,
    env: dict[str, str] | None = None,
    *args: str,
    source: Path = SOURCE,
    output: Path = OUTPUT,
) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    system = replace(
        cli.real_system(), filesystem=fs, env=RENDER_ENV if env is None else env
    )
    code = cli.run(
        ["o11y", "render", "--source", str(source), "--out", str(output), *args],
        system,
        out,
        err,
    )
    return code, out.getvalue(), err.getvalue()


def targets(fs: Fake) -> dict[str, str]:
    return dict(
        line.split("=", 1)
        for line in fs.files[OUTPUT / "release/.env"].splitlines()
        if line.startswith("O11Y_CONFIG_")
    )


def rendered_fake() -> Fake:
    fs = Fake()
    render_fixture(fs)
    assert render_run(fs) == (0, "", "")
    return fs


def o11y_source(tmp_path: Path) -> Path:
    source = next(
        parent / "o11y"
        for parent in Path(__file__).parents
        if (parent / "o11y/compose.yaml").is_file()
    )
    # Copy Bazel's runfile symlinks as files for the renderer. Supply fixed
    # resolver fixtures so rendering also works without private ops files.
    copy = shutil.copytree(source, tmp_path / "source")
    (copy / "config/ts").mkdir(exist_ok=True)
    (copy / "config/ts/resolv.conf").write_text(
        "nameserver 198.51.100.41\nnameserver 198.51.100.106\n", encoding="utf-8"
    )
    (copy / "config/grafana/resolv.conf").write_text(
        "nameserver 127.0.0.11\n"
        "nameserver 198.51.100.41\n"
        "nameserver 198.51.100.106\n"
        "nameserver 198.51.100.129\n"
        "search tailnet.example.invalid us.example.invalid example.invalid\n"
        "options edns0 trust-ad ndots:0\n",
        encoding="utf-8",
    )
    return copy


def test_render_grafana_resolver_and_exclusive_mount(tmp_path: Path) -> None:
    source = o11y_source(tmp_path)
    output = tmp_path / "rendered"
    assert render_run(filesystem.LocalFilesystem(), source=source, output=output) == (
        0,
        "",
        "",
    )
    env = dict(
        line.split("=", 1)
        for line in (output / "release/.env").read_text().splitlines()
    )
    grafana = Path(env["O11Y_CONFIG_GRAFANA"])
    resolver = grafana / "resolv.conf"
    assert resolver.is_file()
    assert resolver.read_bytes() == (source / "config/grafana/resolv.conf").read_bytes()
    directives = [
        line.split()
        for line in resolver.read_text().splitlines()
        if line and not line.startswith("#")
    ]
    assert directives == [
        ["nameserver", "127.0.0.11"],
        ["nameserver", "198.51.100.41"],
        ["nameserver", "198.51.100.106"],
        ["nameserver", "198.51.100.129"],
        ["search", "tailnet.example.invalid", "us.example.invalid", "example.invalid"],
        ["options", "edns0", "trust-ad", "ndots:0"],
    ]
    digest = hashlib.sha256(resolver.read_bytes()).hexdigest()
    assert f"{digest}  ./resolv.conf\n" in (grafana / "MANIFEST.sha256").read_text()
    services = yaml.safe_load((output / "release/compose.yaml").read_text())["services"]
    mounts = [
        (name, volume)
        for name, service in services.items()
        for volume in service.get("volumes", [])
        if "/etc/resolv.conf" in volume
    ]
    assert mounts == [
        ("grafana", "${O11Y_CONFIG_GRAFANA:?}/resolv.conf:/etc/resolv.conf:ro")
    ]


def test_render_identical_reuses_targets_and_recreates_release() -> None:
    fs = rendered_fake()
    before = fs.files.copy(), fs.modes.copy()
    existing = {
        p
        for p in fs.modes
        if OUTPUT / "config" in p.parents and ".incoming-" not in str(p)
    }
    fs.write_atomic(OUTPUT / "release/stale", "remove", 0o600)
    fs.calls.clear()
    assert render_run(fs) == (0, "", "")
    assert (fs.files, fs.modes) == before
    assert not any(call[1] in existing for call in fs.calls)
    assert ("rmdir", OUTPUT / "release") in fs.calls
    # With an explicit root, different output directories contain identical bytes.
    assert render_run(fs, None, "--config-root", "/remote/config") == (0, "", "")
    a = {
        str(p.relative_to(OUTPUT)): data
        for p, data in fs.files.items()
        if OUTPUT in p.parents
    }
    assert render_run(
        fs, None, "--config-root", "/remote/config", output=Path("/second")
    ) == (0, "", "")
    b = {
        str(p.relative_to("/second")): data
        for p, data in fs.files.items()
        if Path("/second") in p.parents
    }
    assert a == b


@pytest.mark.parametrize(
    ("change", "changed"),
    [
        pytest.param("file", "LOKI", id="bats-changed-file-only-own-directory"),
        pytest.param("reserve", "GRAFANA", id="bats-disk-reserve-only-grafana"),
        pytest.param("email", "GRAFANA", id="bats-email-on-off"),
    ],
)
def test_render_changes_only_affected_directory(change: str, changed: str) -> None:
    fs = rendered_fake()
    before = targets(fs)
    env = RENDER_ENV.copy()
    if change == "file":
        fs.files[SOURCE / "config/loki/config.yaml"] += "#"
    elif change == "reserve":
        env["O11Y_DISK_RESERVE_GB"] = "7"
    else:
        env |= RENDER_MAIL
    assert render_run(fs, env) == (0, "", "")
    after = targets(fs)
    assert {key for key in before if before[key] != after[key]} == {
        f"O11Y_CONFIG_{changed}"
    }
    grafana = Path(after["O11Y_CONFIG_GRAFANA"])
    if change == "reserve":
        assert fs.files[grafana / "rules.yaml"] == "7 7516192768\n"
    if change == "email":
        assert (
            fs.files[grafana / "provisioning/alerting.yaml"]
            == "uid: discord\ntype: email\naddresses: $__env{O11Y_ALERT_EMAIL_TO}\n"
        )
        assert render_run(fs) == (0, "", "")
        assert targets(fs) == before
        grafana = Path(before["O11Y_CONFIG_GRAFANA"])
        assert (
            fs.files[grafana / "provisioning/alerting.yaml"]
            == "uid: discord\ndeleteContactPoints: email\n"
        )
        assert "O11Y_ALERT_" not in fs.files[OUTPUT / "release/.env"]
    assert all(
        "@example.invalid" not in data
        for path, data in fs.files.items()
        if OUTPUT / "config" in path.parents
    )


def test_render_release_env_permissions_and_manifests() -> None:
    fs = rendered_fake()
    assert fs.modes[OUTPUT / "config"] == stat.S_IFDIR | 0o700
    assert fs.modes[OUTPUT / "release"] == stat.S_IFDIR | 0o700
    release_files = {p.name for p in fs.files if p.parent == OUTPUT / "release"}
    assert release_files == {
        "compose.yaml",
        "compose.tools.yaml",
        "dummy-s3.env",
        ".env",
        ".env.validate",
        "MANIFEST.sha256",
    }
    assert (
        fs.files[OUTPUT / "release/dummy-s3.env"]
        == "AWS_ACCESS_KEY_ID=dummy-not-a-secret\n"
        "AWS_SECRET_ACCESS_KEY=dummy-not-a-secret\n"
    )
    assert fs.read_bytes(OUTPUT / "release/compose.yaml") == b"compose\r\n"
    check_render_modes(fs)
    env = fs.files[OUTPUT / "release/.env"].splitlines()
    validate = fs.files[OUTPUT / "release/.env.validate"].splitlines()
    assert env[:-1] == validate[:-1]
    assert env[-1] == "O11Y_S3_ENV_FILE=/srv/data/secrets/s3.env"
    assert validate[-1] == "O11Y_S3_ENV_FILE=dummy-s3.env"
    assert env[:4] == [
        *(f"{n}={v}" for n, v in RENDER_ENV.items()),
        "O11Y_LOKI_WAL_DISK_FULL_THRESHOLD=0.90",
    ]
    assert tuple(targets(fs)) == ("O11Y_CONFIG_GRAFANA", "O11Y_CONFIG_LOKI")
    for value in targets(fs).values():
        assert fs.modes[Path(value)] == stat.S_IFDIR | 0o755
        assert Path(value) / "MANIFEST.sha256" in fs.files
    check_render_manifests(fs)
    grafana = Path(targets(fs)["O11Y_CONFIG_GRAFANA"])
    assert fs.files[grafana / "rules.yaml"] == "50 53687091200\n"


def check_render_modes(fs: Fake) -> None:
    for path, mode in fs.modes.items():
        if OUTPUT / "release" in path.parents:
            assert mode == stat.S_IFREG | 0o600
        elif OUTPUT / "config" in path.parents:
            expected = (
                0o755 if stat.S_ISDIR(mode) or path.name == "executable" else 0o644
            )
            assert stat.S_IMODE(mode) == expected


def check_render_manifests(fs: Fake) -> None:
    for path, text in fs.files.items():
        if OUTPUT in path.parents and path.name == "MANIFEST.sha256":
            files = {
                str(p.relative_to(path.parent)): fs.read_bytes(p)
                for p in fs.files
                if path.parent in p.parents and p.name != "MANIFEST.sha256"
            }
            expected = "".join(
                f"{hashlib.sha256(files[n]).hexdigest()}  ./{n}\n"
                for n in sorted(files)
            )
            assert text == expected


@pytest.mark.parametrize(
    ("name", "value"),
    [
        pytest.param(
            "O11Y_LOKI_WAL_DISK_FULL_THRESHOLD", "0.99", id="bats-wal-override"
        ),
        pytest.param("O11Y_GRAFANA_PORT", "13000", id="bats-port-override"),
        pytest.param("O11Y_SECRETS_OWNER", "1000:1000", id="bats-owner-override"),
        pytest.param("O11Y_CLUSTER", "site-a", id="bats-cluster-only-set"),
        ("O11Y_OTLP_GRPC_PORT", "14317"),
        ("O11Y_OTLP_HTTP_PORT", "14318"),
        ("O11Y_HOST_NAME", "local"),
        ("O11Y_ENVIRONMENT", "test"),
    ],
)
def test_render_optional_env(name: str, value: str) -> None:
    fs = rendered_fake()
    baseline = targets(fs)
    for env_file in (".env", ".env.validate"):
        if name != "O11Y_LOKI_WAL_DISK_FULL_THRESHOLD":
            assert f"{name}=" not in fs.files[OUTPUT / "release" / env_file]
    assert render_run(fs, RENDER_ENV | {name: value}) == (0, "", "")
    assert targets(fs) == baseline
    for env_file in (".env", ".env.validate"):
        assert f"{name}={value}\n" in fs.files[OUTPUT / "release" / env_file]


def test_render_real_filesystem_and_new_seam_methods(tmp_path: Path) -> None:
    fs = filesystem.LocalFilesystem()
    root = tmp_path.resolve()
    source, output = root / "source", root / "nested/output"
    render_fixture(fs, source)
    fs.write_atomic(source / "config/loki/raw-text", "\udc80", 0o644)
    fs.write_atomic(source / "config/loki/MANIFEST.sha256", b"stale", 0o644)
    assert render_run(fs, source=source, output=output) == (0, "", "")
    files = {
        p.relative_to(output): p.read_bytes() for p in output.rglob("*") if p.is_file()
    }
    assert render_run(fs, source=source, output=output) == (0, "", "")
    assert {
        p.relative_to(output): p.read_bytes() for p in output.rglob("*") if p.is_file()
    } == files
    assert stat.S_IMODE((output / "release").stat().st_mode) == 0o700
    assert fs.read_bytes(output / "release/compose.yaml") == b"compose\r\n"
    assert [data for path, data in files.items() if path.name == "raw-text"] == [
        b"\x80"
    ]
    binary = root / "binary"
    fs.write_atomic(binary, b"\x00\xff\r\n", 0o640)
    assert fs.read_bytes(binary) == b"\x00\xff\r\n"
    fs.rename(binary, root / "renamed")
    assert not binary.exists()
    assert (root / "renamed").read_bytes() == b"\x00\xff\r\n"
    fs.mkdir(root / "empty")
    fs.rmdir(root / "empty")
    assert not (root / "empty").exists()


def test_render_usage_and_help(capsys: pytest.CaptureFixture[str]) -> None:
    cases: list[list[str]] = [
        [],
        ["--source", "/source"],
        ["--out", "/out"],
        ["--source", "/source", "--out", "/out", "--config-root", "relative"],
    ]
    for args in cases:
        with pytest.raises(SystemExit) as exc:
            cli.parser().parse_args(["o11y", "render", *args])
        assert exc.value.code == 2
    with pytest.raises(
        argparse.ArgumentTypeError, match=r"^--config-root must be an absolute path$"
    ):
        command.absolute_path("relative")
    assert command.absolute_path("/absolute") == Path("/absolute")
    with pytest.raises(SystemExit) as exc:
        cli.parser().parse_args(["o11y", "render", "--help"])
    assert exc.value.code == 0
    help_text = capsys.readouterr().out
    assert "--source" in help_text
    assert "--out" in help_text
    assert "--config-root" in help_text


def test_render_uses_system_cwd_for_relative_paths() -> None:
    fs = Fake()
    render_fixture(fs, Path("/work/stack"))
    system = replace(world(fs), cwd=Path("/work"), env=RENDER_ENV)
    out, err = io.StringIO(), io.StringIO()
    assert (
        cli.run(
            ["o11y", "render", "--source", "stack", "--out", "a/../output"],
            system,
            out,
            err,
        )
        == 0
    )
    assert out.getvalue() == err.getvalue() == ""
    assert (
        "O11Y_CONFIG_LOKI=/work/output/config/loki-"
        in fs.files[Path("/work/output/release/.env")]
    )


@pytest.mark.parametrize(
    ("mode", "expected"),
    [(0o001, 0o755), (0o010, 0o755), (0o100, 0o755), (0o002, 0o644), (0o600, 0o644)],
)
def test_config_executable_permissions(mode: int, expected: int) -> None:
    fs = Fake()
    render_fixture(fs)
    fs.modes[SOURCE / "config/loki/executable"] = stat.S_IFREG | mode
    fs.files[SOURCE / "config/loki/executable"] = "@O11Y_DISK_RESERVE_GB@"
    assert render_run(fs) == (0, "", "")
    path = Path(targets(fs)["O11Y_CONFIG_LOKI"]) / "executable"
    assert stat.S_IMODE(fs.modes[path]) == expected


def test_render_parser_paths() -> None:
    args = cli.parser().parse_args(
        [
            "o11y",
            "render",
            "--source",
            "/source",
            "--out",
            "/out",
            "--config-root",
            "/config",
        ]
    )
    assert args.source == Path("/source")
    assert args.out == Path("/out")
    assert args.config_root == Path("/config")


def test_render_includes_arbitrary_config_directories() -> None:
    fs = Fake()
    render_fixture(fs)
    fs.write_atomic(SOURCE / "compose.init.yaml", "unused", 0o644)
    fs.mkdir(SOURCE / "config/postgres")
    fs.write_atomic(SOURCE / "config/postgres/file", "ordinary", 0o644)
    assert render_run(fs) == (0, "", "")
    target = Path(targets(fs)["O11Y_CONFIG_POSTGRES"])
    assert fs.files[target / "file"] == "ordinary"
    assert OUTPUT / "release/compose.init.yaml" not in fs.files


@pytest.mark.parametrize("hostname", ["", "host-c-o11y"])
@pytest.mark.parametrize("fixed", ["", "false", "true"])
def test_render_opt_in_network(tmp_path: Path, hostname: str, fixed: str) -> None:
    source = o11y_source(tmp_path)
    output = tmp_path / "rendered"
    inputs = RENDER_ENV | {"O11Y_TS_HOSTNAME": hostname, "O11Y_FIXED_ADDRESSES": fixed}
    assert render_run(
        filesystem.LocalFilesystem(), inputs, source=source, output=output
    ) == (
        0,
        "",
        "",
    )
    text = (output / "release/compose.yaml").read_text()
    assert "@O11Y_" not in text
    document = yaml.safe_load(text)
    services = document["services"]
    assert "grafana-tls" not in services
    assert ("ts" in services) == bool(hostname)
    assert ("networks" in document) == (fixed == "true")
    for number, name in enumerate(
        ("ts", "loki", "tempo", "mimir", "alloy", "grafana", "grafana-owner"), 2
    ):
        if name not in services:
            continue
        service = services[name]
        assert ("extra_hosts" in service) == (fixed == "true")
        assert ("networks" in service) == (fixed == "true")
        if fixed == "true":
            assert service["networks"] == {
                "default": {"ipv4_address": f"203.0.113.{number}"}
            }
            assert service["extra_hosts"] == [
                f"{n}:203.0.113.{i}"
                for i, n in enumerate(
                    ("ts", "loki", "tempo", "mimir", "alloy", "grafana"), 2
                )
            ]
    if fixed == "true":
        assert document["networks"] == {
            "default": {
                "ipam": {
                    "config": [
                        {"subnet": "203.0.113.0/24", "ip_range": "203.0.113.128/25"}
                    ]
                }
            }
        }
    if hostname:
        sidecar = services["ts"]
        assert sidecar["environment"] == {
            "TS_AUTH_ONCE": "true",
            "TS_EXTRA_ARGS": "--advertise-tags=tag:o11y",
            "TS_HOSTNAME": "${O11Y_TS_HOSTNAME:?}",
            "TS_STATE_DIR": "/var/lib/tailscale",
            "TS_USERSPACE": "true",
            "TS_OUTBOUND_HTTP_PROXY_LISTEN": (
                {"true": "203.0.113.2:1055"}.get(fixed, "0.0.0.0:1055")
            ),
            **({"TS_SERVE_CONFIG": "/config/serve.json"} if fixed == "true" else {}),
        }
        assert (
            sidecar["image"]
            == "${REGISTRY_CACHE_HOST:?Set REGISTRY_CACHE_HOST}/cache/dockerhub/"
            "tailscale/tailscale:v1.106.4@sha256:"
            "f35eb2bb8142b452a8f3bd04b163406200c3a28cb11437b539efdec9bad23a9c"
        )
        assert sidecar["mem_limit"] == "256m"
        assert "ports" not in sidecar
        assert sidecar["volumes"] == [
            "${O11Y_DATA_DIR:?}/ts:/var/lib/tailscale",
            "${O11Y_CONFIG_TS:?}/resolv.conf:/etc/resolv.conf:ro",
            *(
                ["${O11Y_CONFIG_TS:?}/serve.json:/config/serve.json:ro"]
                if fixed == "true"
                else []
            ),
        ]
        env = dict(
            line.split("=", 1)
            for line in (output / "release/.env").read_text().splitlines()
        )
        assert env["O11Y_TS_HOSTNAME"] == hostname
        assert (
            Path(env["O11Y_CONFIG_TS"]) / "resolv.conf"
        ).read_text() == "nameserver 198.51.100.41\nnameserver 198.51.100.106\n"
        # Tailnet clients reach Alloy's OTLP/HTTP receiver through the sidecar.
        assert json.loads((Path(env["O11Y_CONFIG_TS"]) / "serve.json").read_text()) == {
            "TCP": {"4318": {"TCPForward": "alloy:4318"}}
        }
    baseline = yaml.safe_load(
        model.substitute(
            source.joinpath("compose.yaml").read_text(),
            model.Settings((), 50, email=False),
        )
    )
    services.pop("ts", None)
    for service in services.values():
        service.pop("networks", None)
        service.pop("extra_hosts", None)
    document.pop("networks", None)
    document.pop("x-hosts", None)
    assert document == baseline


def test_disabled_sidecar_keeps_later_config_directories() -> None:
    fs = rendered_fake()
    for name in ("ts", "z"):
        fs.mkdir(SOURCE / "config" / name)
        fs.write_atomic(SOURCE / "config" / name / "resolv.conf", b"resolver\n", 0o644)
    assert render_run(fs) == (0, "", "")
    assert "O11Y_CONFIG_TS" not in targets(fs)
    assert "O11Y_CONFIG_Z" in targets(fs)


def test_render_settings_job_alert_rules(tmp_path: Path) -> None:
    source = o11y_source(tmp_path)
    output = tmp_path / "rendered"
    assert render_run(filesystem.LocalFilesystem(), source=source, output=output) == (
        0,
        "",
        "",
    )
    rules = yaml.safe_load(next(output.rglob("alerting/rules.yaml")).read_text())
    [group] = [group for group in rules["groups"] if group["name"] == "settings-job"]
    fault, silence = group["rules"]
    assert [fault["uid"], silence["uid"]] == [
        "settings-memory-fault",
        "settings-job-silent",
    ]
    for rule, limit in ((fault, 1), (silence, 0)):
        assert rule["noDataState"] == "OK"
        assert "notification_settings" not in rule
        assert rule["labels"]["service"] == "settings-job"
        query, threshold = rule["data"]
        assert query["datasourceUid"] == "loki"
        assert query["model"]["queryType"] == "instant"
        assert "label_format host_name=host" in query["model"]["expr"]
        assert threshold["refId"] == rule["condition"]
        assert threshold["model"]["expression"] == query["refId"]
        assert threshold["model"]["conditions"] == [
            {"evaluator": {"type": "gt", "params": [limit]}}
        ]
    assert 'fresh!="unknown"' in fault["data"][0]["model"]["expr"]
    assert "unless on (host_name)" in silence["data"][0]["model"]["expr"]


def test_default_release_bytes(tmp_path: Path) -> None:
    source = o11y_source(tmp_path)
    output = tmp_path / "rendered"
    assert render_run(
        filesystem.LocalFilesystem(),
        None,
        "--config-root",
        "/srv/render/config",
        source=source,
        output=output,
    ) == (0, "", "")
    files = {
        str(p.relative_to(output)): p.read_bytes()
        for p in output.rglob("*")
        if p.is_file()
    }
    # Snapshot of all rendered bytes and filenames.
    assert hashlib.sha256(model.manifest(files).encode()).hexdigest() == (
        "9c1363037acc3e45c99acf8202a7678101feecbcf73f33c421a32f0050b7297e"
    )


def test_alloy_otlp_http_idle_timeout_at_least_120s(tmp_path: Path) -> None:
    source = o11y_source(tmp_path)
    output = tmp_path / "rendered"
    assert render_run(
        filesystem.LocalFilesystem(), None, source=source, output=output
    ) == (0, "", "")
    config = next(output.rglob("config.alloy")).read_text()
    receiver = config.split('otelcol.receiver.otlp "default" {', 1)[1]
    http = receiver.split("http {", 1)[1].split("}", 1)[0]
    match = re.search(r'^\s*idle_timeout\s*=\s*"(\d+)(s|m)"$', http, re.MULTILINE)
    assert match, http
    seconds = int(match[1]) * (60 if match[2] == "m" else 1)
    assert seconds >= 120


@pytest.mark.parametrize("fixed", ["false", "true"])
@pytest.mark.parametrize("hostname", ["", "host-c-o11y"])
def test_render_tls_proxy(tmp_path: Path, fixed: str, hostname: str) -> None:
    source = o11y_source(tmp_path)
    output = tmp_path / "rendered"
    inputs = RENDER_ENV | {
        "O11Y_TS_HOSTNAME": hostname,
        "O11Y_FIXED_ADDRESSES": fixed,
        "O11Y_GRAFANA_TLS_CERT_DIR": "/srv/o11y/tls",
    }
    assert render_run(
        filesystem.LocalFilesystem(),
        inputs,
        source=source,
        output=output,
    ) == (0, "", "")
    services = yaml.safe_load((output / "release/compose.yaml").read_text())["services"]
    assert ("ts" in services) == bool(hostname)
    proxy = services["grafana-tls"]
    expected = json.loads(
        (Path(__file__).parent / "testdata/render-tls-proxy.json").read_text()
    )
    assert proxy["depends_on"]["grafana"] == expected["grafana_dependency"]
    assert services["grafana"]["healthcheck"]["test"] == expected["probe"]
    for key, value in expected["proxy"].items():
        if key == "image":
            value = (
                "${REGISTRY_CACHE_HOST:?Set REGISTRY_CACHE_HOST}/cache/dockerhub/library/"
                + value
            )
        assert proxy[key] == value
    assert "ports" not in proxy
    assert proxy.get("networks", {}) == (
        {"default": {"ipv4_address": "203.0.113.9"}} if fixed == "true" else {}
    )
    environment = dict(
        line.split("=", 1)
        for line in (output / "release/.env").read_text().splitlines()
    )
    assert environment["O11Y_GRAFANA_TLS_CERT_DIR"] == "/srv/o11y/tls"
    config = (Path(environment["O11Y_CONFIG_GRAFANA_TLS"]) / "nginx.conf").read_text()
    assert "@O11Y_" not in config
    assert (
        "listen " + ("203.0.113.9:" if fixed == "true" else "") + "8443 ssl;" in config
    )
    assert (
        "proxy_pass http://"
        + ("203.0.113.7" if fixed == "true" else "grafana")
        + ":3000;"
        in config
    )
    for directive in expected["directives"]:
        assert directive in config
    assert model_validate.compose({"services": services}, {}) == []
