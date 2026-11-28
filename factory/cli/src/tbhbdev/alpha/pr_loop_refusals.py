"""Track repeated launcher refusals at one pull request head."""

from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

REFUSE_STOP = 2
_MAX_LAST_LENGTH = 160
_REFUSAL_KEYS = frozenset({"refused_head", "refused_n", "refused_last"})

type _Kind = Literal["wait", "needs_model"]


def _count(recorded: Mapping[str, object], key: str) -> int:
    value = recorded.get(key)
    return value if isinstance(value, int) else 0


def launches_stopped(recorded: Mapping[str, object], head: str) -> str | None:
    """Return the stop reason once refusals at ``head`` reach ``REFUSE_STOP``."""
    count = _count(recorded, "refused_n")
    if recorded.get("refused_head") != head or count < REFUSE_STOP:
        return None
    last = recorded.get("refused_last", "")
    return (
        f"launches stopped after {count} refusals at {head[:8]}"
        f" (last: {last}); a new head or `set ... no_host=0` resumes"
    )


def record_refusal(
    recorded: Mapping[str, object],
    head: str,
    what: str,
    output: str,
    host_names: Iterable[str],
) -> tuple[dict[str, object], _Kind, str]:
    """Record one launcher refusal and decide whether to wait or stop."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    last = lines[-1] if lines else ""
    for name in sorted(host_names, key=len, reverse=True):
        last = last.replace(name, "host")
    last = last[:_MAX_LAST_LENGTH]
    count = (
        _count(recorded, "refused_n") + 1 if recorded.get("refused_head") == head else 1
    )
    updates: dict[str, object] = {
        "refused_head": head,
        "refused_n": count,
        "refused_last": last,
        "no_host": _count(recorded, "no_host") + 1,
    }
    if count < REFUSE_STOP:
        return (
            updates,
            "wait",
            f"{what}: launch refused ({count} of {REFUSE_STOP}): {last}",
        )
    return (
        updates,
        "needs_model",
        (
            f"{what}: launch refused {count} times at {head[:8]},"
            f" launches stopped until the head changes or `set ... no_host=0`: {last}"
        ),
    )


def clear_refusals(recorded: Mapping[str, object]) -> dict[str, object]:
    """Return a copy of ``recorded`` without the refusal-tracking keys."""
    return {key: value for key, value in recorded.items() if key not in _REFUSAL_KEYS}
