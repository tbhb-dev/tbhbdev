"""Format run-host telemetry configuration, attributes, and command logs."""

import json
import shlex

from tbhbdev.alpha.agent.model import Harness, RunRequest

_ENV_OVERRIDE = "shell_environment_policy.set."


def otel_config(endpoint: str) -> str:
    """A Codex config with an `[otel]` table that exports traces and metrics.

    ENDPOINT is a base URL, and each signal gets its own OTLP/HTTP path. The
    table leaves out the log exporter on purpose: Codex logs tool arguments and
    an output preview, so `log_user_prompt = false`, which guards only the
    prompt text, wouldn't keep a credential or a file out of the export.
    The table has no headers, so it holds no secret.
    """
    base = endpoint.removesuffix("/")

    def exporter(signal_path: str) -> str:
        url = json.dumps(f"{base}/v1/{signal_path}")
        return f'{{ otlp-http = {{ endpoint = {url}, protocol = "binary" }} }}'

    return (
        "[otel]\n"
        f"trace_exporter = {exporter('traces')}\n"
        f"metrics_exporter = {exporter('metrics')}\n"
        "log_user_prompt = false\n"
    )


def resource_attributes(
    endpoint: str | None, request: RunRequest, *, host: str, run_name: str
) -> dict[str, str]:
    """OpenTelemetry resource attributes that name the host, account and run.

    They also name the repository, the run kind, the harness and the model, so
    one query can group runs by any of them. The request parser limits each
    value to characters that need no escaping here. A run without a configured
    endpoint gets none, so it stays as it was. The launch's `--attr` pairs follow, and
    the run's own attributes win over a pair with the same key.
    """
    if endpoint is None:
        return {}
    pairs = {
        "host.name": host,
        "tbhb.account": request.account,
        "tbhb.run.id": run_name,
        "tbhb.repo": request.repo,
        "tbhb.run.kind": str(request.kind),
        "tbhb.harness": str(request.harness),
        "tbhb.model": request.model,
    }
    pairs |= {key: v for key, v in request.attributes if key not in pairs}
    return {
        "OTEL_RESOURCE_ATTRIBUTES": ",".join(
            f"{key}={value}" for key, value in pairs.items()
        )
    }


def refusal_endpoint(endpoint: str | None) -> dict[str, str]:
    """The plain endpoint variable that lets a guard post refusal records.

    Every run with an endpoint gets it, whatever the harness. A Codex run keeps
    its collector table in `config.toml` and gets no `OTEL_EXPORTER_OTLP_*`
    variable, which could change how Codex's own exporter behaves.
    """
    if endpoint is None:
        return {}
    return {"TBHB_TELEMETRY_ENDPOINT": endpoint.removesuffix("/")}


def claude_export(endpoint: str | None, harness: Harness) -> dict[str, str]:
    """The environment that turns on Claude Code's built-in OTLP export.

    Model requests and tool results leave as metrics and log events, and
    ENDPOINT is a base URL that the exporter extends with each signal's path.
    The two `OTEL_LOG_*` flags are set to `0` rather than left unset, so that
    neither prompt text nor tool arguments leave the host whatever the
    surrounding environment holds. The variables carry no header, so no secret.
    A run that isn't a Claude run, or has no endpoint, gets none.
    """
    if endpoint is None or harness is not Harness.CLAUDE:
        return {}
    return {
        "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
        "OTEL_METRICS_EXPORTER": "otlp",
        "OTEL_LOGS_EXPORTER": "otlp",
        "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
        "OTEL_EXPORTER_OTLP_ENDPOINT": endpoint.removesuffix("/"),
        "OTEL_LOG_USER_PROMPTS": "0",
        "OTEL_LOG_TOOL_DETAILS": "0",
    }


def argv_log_line(command: tuple[str, ...]) -> str:
    """COMMAND as one log line, without the environment values it sets.

    A Codex run's argv carries the permissions table, which is what a sandbox
    failure needs, and the brief by path or on stdin. The `-c` overrides that set
    the run's environment hold credential-adjacent values, so they stay out.
    """
    shown: list[str] = []
    previous = ""
    for word in command:
        if previous == "-c" and word.startswith(_ENV_OVERRIDE):
            shown.pop()
        else:
            shown.append(word)
        previous = word
    return "argv: " + shlex.join(shown)
