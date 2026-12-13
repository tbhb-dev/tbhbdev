# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Shared validation fixtures and fake runner for `o11y validate` tests."""

import io
import json
import stat
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, override

from tbhbops.o11y import validate as model_validate

from tbhbops_cli import cli
from tbhbops_cli.o11y.runner import Result, SubprocessRunner
from tbhbops_cli.testing.o11y_fixture import SOURCE, Fake, world

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


def validation_panels(names: tuple[str, ...]) -> list[model_validate.Document]:
    """Build synthetic stack-health dashboard panels for `names`."""
    memory = [
        {"expr": f'process_resident_memory_bytes{{job="o11y/{name}"}} / 805306368'}
        for name in names
        if name != "rustfs"
    ]
    memory.append(
        {
            "expr": (
                "max(rustfs_system_process_resident_memory_bytes"
                '{job="o11y/rustfs"}) / 805306368'
            )
        }
    )
    samples = [
        {"expr": (f'scrape_samples_post_metric_relabeling{{job="o11y/{name}"}} / 3000')}
        for name in names
        if name != "rustfs"
    ]
    return [
        {
            "id": 1,
            "title": "Resident memory against mem_limit",
            "datasource": {"uid": "mimir"},
            "targets": memory,
        },
        {
            "id": 2,
            "title": "Scraped samples against sample_limit",
            "datasource": {"uid": "mimir"},
            "targets": samples,
        },
    ]


def validation_fixture() -> Fake:
    """Populate a fake filesystem with a minimal valid o11y source tree."""
    fs = Fake()
    scrapes = ""
    services: dict[str, model_validate.Document] = {}
    for name in ("alloy", "grafana", "loki", "mimir", "rustfs", "tempo"):
        services[name] = {"image": f"{name}:pinned", "mem_limit": "768m"}
    services["alloy"].update(
        environment={"GOMEMLIMIT": "600MiB"},
        stop_grace_period="30s",
        command=["run", "--stability.level=experimental"],
        ports=["127.0.0.1:4317:4317"],
    )
    services["grafana"].update(
        environment={"GF_SMTP_PASSWORD__FILE": "/run/o11y/alert_smtp_password"},
        volumes=[
            f"${{O11Y_DATA_DIR:?}}/secrets/{name}:/run/o11y/{name}:ro"
            for name in ("alert_discord_webhook_url", "alert_smtp_password")
        ],
    )
    panels = validation_panels(tuple(services))
    for name in services:
        if name != "rustfs":
            scrapes += (
                f'prometheus.scrape "{name}" {{\n'
                f' targets = [{{"job" = "o11y/{name}"}}]\n'
                " sample_limit = 3000\n label_limit = 40\n"
                ' body_size_limit = "16MiB"\n}\n'
            )
    alloy = (
        scrapes
        + """prometheus.remote_write "mimir" {
 endpoint {
   queue_config {
    capacity = 5000
   }
 }
 wal {}
}
otelcol.receiver.otlp "self" {
 http {}
}
otelcol.exporter.otlphttp "mimir_self" {
 sending_queue {
  sizer = "items"
  queue_size = 12000
 }
}
"""
    )
    content = {
        "compose.yaml": json.dumps({"services": services}),
        "compose.tools.yaml": '{"services":{}}',
        "config/alloy/config.alloy": alloy,
        "config/grafana/dashboards/general/stack-health.json": json.dumps(
            {"uid": "health", "title": "Health", "panels": panels}
        ),
        (
            "config/grafana/provisioning/datasources/datasources.yaml"
        ): '{"datasources":[{"uid":"mimir"}]}',
        "config/grafana/provisioning/alerting/alerting.yaml": (
            "url: $__file{/run/o11y/alert_discord_webhook_url}"
        ),
        "config/grafana/provisioning/alerting/rules.yaml": (
            "rustfs_system_process_resident_memory_bytes"
            '{job="o11y/rustfs"}) / 805306368\n'
        ),
        **{
            f"config/{name}/config.yaml": "valid" for name in ("loki", "tempo", "mimir")
        },
    }
    for name, text in content.items():
        path = SOURCE / name
        for parent in reversed(path.parents):
            if parent not in fs.modes:
                fs.mkdir(parent)
        fs.write_atomic(path, text, 0o644)
    fs.modes[Path("/var/run/docker.sock")] = stat.S_IFSOCK | 0o600
    return fs


STABILITY_LOG = (
    "Error: /etc/alloy/config.alloy:1:1: component "
    '"otelcol.processor.deltatocumulative" is at stability '
    'level "experimental", which is below the minimum '
    'allowed stability level "generally-available". Use '
    "--stability.level command-line flag to enable "
    '"experimental" features\nError: validation failed\n'
)


@dataclass
class ValidationRunner(SubprocessRunner):
    """Fake `SubprocessRunner` for `o11y validate` Docker calls."""

    replacements: dict[int, Result] = field(default_factory=dict)
    calls: list[tuple[list[str], dict[str, str], int]] = field(default_factory=list)

    @override
    def run(  # one canned response per Docker operation
        self,
        argv: Sequence[str],
        env: Mapping[str, str],
        timeout: int,
        *,
        input_data: str | None = None,
    ) -> Result:
        assert input_data is None
        self.calls.append((list(argv), dict(env), timeout))
        index = len(self.calls)
        if index in self.replacements:
            return self.replacements[index]
        if argv[1:3] == ["context", "show"]:
            return Result(0, "default\n")
        if argv[1:3] == ["context", "inspect"]:
            return Result(0, "unix:///var/run/docker.sock\n")
        if argv[1] == "info":
            return Result(0, "docker-desktop|Docker Desktop\n")
        if argv[1] == "version":
            return Result(0, "1.44\n")
        if argv[-2:] == ["--format", "json"]:
            return Result(
                0,
                json.dumps(
                    {
                        "services": {
                            name: {
                                "image": name + ":pinned",
                                "command": ["run", "--stability.level=experimental"],
                            }
                            for name in ("loki", "tempo", "mimir", "alloy")
                        }
                    }
                ),
            )
        if argv[-2:] == ["validate", "/etc/alloy/config.alloy"]:
            return Result(1, STABILITY_LOG)
        if argv[-1].startswith("/invalid/") or any(
            arg.startswith("-config.file=/invalid/") for arg in argv
        ):
            return Result(
                1,
                (
                    "field not_a_loki_section not found\nfield "
                    "not_a_tempo_section not found\nfield "
                    "not_a_mimir_section not found\ncomponent "
                    '"otelcol.exporter.otlp.missing.input" does not exist'
                ),
            )
        return Result(0)


def validate_run(
    fs: Fake, runner: ValidationRunner, env: dict[str, str] | None = None
) -> tuple[int, str, str]:
    """Run `o11y validate` against `fs` and `runner`."""
    out, err = io.StringIO(), io.StringIO()
    system = replace(
        world(fs),
        runner=runner,
        platform="darwin",
        env=env or {"HOME": "/operator", "PATH": "/bin"},
    )
    code = cli.run(["o11y", "validate", "--source", str(SOURCE)], system, out, err)
    return code, out.getvalue(), err.getvalue()
