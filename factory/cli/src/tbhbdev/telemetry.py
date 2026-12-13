"""Best-effort telemetry for agent launches, loaded only during exec."""

import json
import math
import os
import re
import stat
import sys
import time
from contextlib import suppress
from http.client import HTTPConnection, HTTPSConnection
from importlib.metadata import version
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from tbhbdev import userconfig
from tbhbdev.userconfig_model import TELEMETRY_EXPORT_KEYS, ConfigError

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from tbhbdev.userconfig_model import TelemetryConfig

type AttributeValue = str | int | float

_REASON_VALUES = frozenset(
    {
        "load",
        "memory",
        "pressure",
        "heal",
        "unreadable",
        "brief",
        "schema",
        "slot-full",
        "reserve",
        "factory-stopped",
    }
)
_NUMERIC_KEYS = frozenset(
    {
        "tbhb.agent.host.load",
        "tbhb.agent.host.cpus",
        "tbhb.agent.host.memory_available_kib",
        "tbhb.agent.host.pressure",
        "tbhb.agent.host.recent_admitted",
        "tbhb.agent.host.held_slots",
        "tbhb.run.launch.prepare_seconds",
        "tbhb.run.launch.admit_seconds",
        "tbhb.run.launch.ship_seconds",
        "tbhb.run.launch.start_seconds",
        "tbhb.run.launch.poll_seconds",
    }
)

_KEYS = TELEMETRY_EXPORT_KEYS
_MANAGED_SETTINGS = {
    "darwin": Path("/Library/Application Support/ClaudeCode/managed-settings.json"),
    "linux": Path("/etc/claude-code/managed-settings.json"),
}
_SETTINGS_READ_LIMIT = 64 * 1024 + 1  # The extra byte detects oversize files.
_REPORTED = Lock()
_CALL_TIMEOUT = 1.0  # Seconds; a down endpoint must not hold the command.
_PATH_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_PATH_WORDS = 3


def _apply_settings(path: Path, source: str, sources: dict[str, str]) -> None:
    try:
        # Avoid waiting on a FIFO in place of a settings file.
        with open(
            path,
            "rb",
            buffering=0,
            opener=lambda name, flags: os.open(name, flags | os.O_NONBLOCK),
        ) as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return
            data = stream.read(_SETTINGS_READ_LIMIT)
            if len(data) == _SETTINGS_READ_LIMIT:
                return
            settings: object = json.loads(data.decode())
    except OSError, ValueError, RecursionError:
        return
    if not isinstance(settings, dict) or not isinstance(
        env := settings.get("env"), dict
    ):
        return
    for key in _KEYS:
        if key in sources:
            continue
        value: object = env.get(key)
        if isinstance(value, str) and value:
            # An unrepresentable value, such as one with a NUL, leaves the key unset.
            with suppress(ValueError):
                userconfig.set_telemetry_export_value(key, value)
                sources[key] = source


def _resolve_settings(config: TelemetryConfig) -> None:
    if config.endpoint_override is not None:
        userconfig.set_telemetry_export_value(_KEYS[0], config.endpoint_override)
    if config.disabled:
        return
    sources = config.sources.copy()
    managed = _MANAGED_SETTINGS.get(sys.platform)
    if len(sources) < len(_KEYS) and managed is not None:
        _apply_settings(managed, "managed", sources)
    if len(sources) < len(_KEYS):
        with suppress(RuntimeError):  # Path.home() can fail for an unknown account.
            directory = config.claude_config_dir
            config_dir = Path(directory) if directory else Path.home() / ".claude"
            _apply_settings(config_dir / "settings.json", "user", sources)

    _report(sources)


def _report(sources: dict[str, str]) -> None:
    details = "; ".join(f"{key} from {sources.get(key, 'none')}" for key in _KEYS)
    warning = (
        ""
        if len(sources) == len(_KEYS)
        else "; warning: the exporter may drop the launch trace"
    )
    _write_diagnostic(f"telemetry: {details}{warning}\n")


def _write_diagnostic(line: str) -> None:
    stderr = sys.stderr
    if stderr is None or stderr.closed:
        return
    # Claim the only report for this process without waiting or retrying the write.
    if _REPORTED.acquire(blocking=False):
        with suppress(OSError, ValueError):
            if sys.__stderr__ is stderr:
                # A failed buffered write can be retried during interpreter shutdown.
                os.write(stderr.fileno(), line.encode())
            else:
                stderr.write(line)
                stderr.flush()


def attributes(**values: AttributeValue) -> None:
    with suppress(Exception):
        from tbhb_telemetry import instrumentation  # noqa: PLC0415 -- exec-only optional instrumentation

        instrumentation.set_attributes(
            **{
                k: v
                for k, v in values.items()
                if isinstance(v, str) and k != "tbhb.agent.reason"
            }
        )
        extra = {
            k: v
            for k, v in values.items()
            if (k == "tbhb.agent.reason" and isinstance(v, str) and v in _REASON_VALUES)
            or (
                k in _NUMERIC_KEYS
                and isinstance(v, int | float)
                and not isinstance(v, bool)
                and math.isfinite(v)
            )
        }
        state = getattr(instrumentation, "_state", None)
        if extra and state is not None:
            for key, value in extra.items():
                state.attributes[key] = value
                if state.root is not None:
                    state.root.set_attribute(key, value)


def _parent_name(pid: int) -> str:
    name = ""
    with suppress(OSError):
        name = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8").strip()
    return name


def _call_path(argv: Sequence[str]) -> str:
    words: list[str] = []
    for word in argv[:_PATH_WORDS]:
        if not _PATH_WORD.fullmatch(word):
            break
        words.append(word)
    return " ".join(("tbhbdev", *words))


def call_line(argv: Sequence[str]) -> None:
    """Send one log line for the call ARGV to the OTLP endpoint, if one is set.

    The line has the command path, the caller's parent process, the run ID and
    the time. A failed send changes nothing the command prints or returns.
    """
    with suppress(Exception):
        config = userconfig.load_telemetry()
        endpoint = (config.endpoint_override or os.environ.get(_KEYS[0], "")).strip()
        if config.disabled or not endpoint:
            return
        ppid = os.getppid()
        values = {
            "tbhb.command.path": _call_path(argv),
            "process.parent_pid": str(ppid),
            "process.parent_name": _parent_name(ppid),
            "tbhb.run.id": os.environ.get("TBHB_RUN_ID", ""),
        }
        record = {
            "timeUnixNano": str(time.time_ns()),
            "body": {"stringValue": f"call {values['tbhb.command.path']}"},
            "attributes": [
                {"key": key, "value": {"stringValue": value}}
                for key, value in values.items()
                if value
            ],
        }
        body = {
            "resourceLogs": [
                {
                    "resource": {
                        "attributes": [
                            {
                                "key": "service.name",
                                "value": {"stringValue": "tbhbdev-python"},
                            }
                        ]
                    },
                    "scopeLogs": [{"logRecords": [record]}],
                }
            ]
        }
        url = urlsplit(f"{endpoint.rstrip('/')}/v1/logs")
        connect = {"http": HTTPConnection, "https": HTTPSConnection}[url.scheme]
        connection = connect(url.netloc, timeout=_CALL_TIMEOUT)
        try:
            connection.request(
                "POST",
                url.path,
                body=json.dumps(body).encode(),
                headers={"Content-Type": "application/json"},
            )
            connection.getresponse().read()
        finally:
            connection.close()


def command(verb: str, main: Callable[[], int]) -> int:
    try:
        config = userconfig.load_telemetry()
    except ConfigError as exc:
        _write_diagnostic(f"telemetry: {exc}\n")
        return main()

    result = 0  # pragma: no mutate -- read only after main assigns it
    error: BaseException | None = None
    started = False  # pragma: no mutate -- None takes the same fallback path

    def launch() -> int:
        nonlocal result, error, started
        started = True
        attributes(**{"tbhb.agent.outcome": "failed"})
        try:
            result = main()
        except BaseException as exc:
            error = exc
            raise
        return result

    # A telemetry failure before main falls back; one after main keeps its result.
    with suppress(Exception):
        with suppress(Exception):
            _resolve_settings(config)

        from tbhb_telemetry import instrumentation  # noqa: PLC0415 -- other commands must not import it

        def resolved() -> int:
            with suppress(Exception):
                for key in ("agent", verb):
                    instrumentation.resolve(key)
                instrumentation.materialize()
            return launch()

        name = "tbhbdev"
        instrumentation.command(name, version=version(name), main=resolved)
    if error is not None:
        raise error
    return result if started else launch()
