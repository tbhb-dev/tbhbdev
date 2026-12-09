"""Rehearse undoing the issue writer switch from a scenario, writing nothing."""

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

WRITERS = frozenset({"github", "vault"})
RESTORES = 2
DIGESTS = ("records", "plans", "picker", "precedent")


@dataclass
class _Undo:
    """One undo: both writers fenced, a staged tree restored twice, then a verdict."""

    live: str
    source: str
    ceiling: int
    expiry: int
    authority: str = ""
    epoch: int = 1
    fenced: set[str] = field(default_factory=set)
    started_at: int | None = None
    returned_at: int | None = None
    recovered: int | None = None
    drained: bool = False
    exported: bool = False
    restores: list[dict[str, str]] = field(default_factory=list)
    installed: bool = False
    reopened: bool = False
    reason: str | None = None
    accepted: list[str] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    blocks: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.authority = self.live

    def require(self, block: str, *, ready: bool) -> bool:
        if not ready:
            self.blocks.append(block)
        return ready

    def fence(self, writer: str, at: int) -> None:
        self.fenced.add(writer)
        if self.started_at is None:
            self.started_at = at

    def hand_over(self, writer: str, at: int) -> None:
        self.authority = writer
        self.epoch += 1
        self.fenced.clear()
        self.returned_at = at

    def install(self, at: int) -> None:
        if not self.require(
            "install after the undo ended", ready=not (self.installed or self.reopened)
        ):
            return
        if not self.require(
            "install needs two restores", ready=len(self.restores) == RESTORES
        ):
            return
        first, second = self.restores
        differing = [k for k in DIGESTS if first.get(k) != second.get(k)]
        elapsed = at - cast("int", self.started_at)
        if differing:
            self.reason = f"digest mismatch: {differing}"
        elif elapsed > self.expiry:
            self.reason = f"expired at minute {elapsed} > {self.expiry}"
        else:
            self.installed = True
            self.hand_over(self.source, at)

    def reopen(self, at: int) -> None:
        if self.require(
            "reopen after the undo ended", ready=not (self.installed or self.reopened)
        ):
            self.reopened = True
            self.hand_over("github", at)

    def write(self, event: dict[str, object], at: int) -> None:
        label = str(event["id"])
        writer = event["writer"]
        live = writer == self.authority and writer not in self.fenced
        if live and event["epoch"] == self.epoch:
            self.accepted.append(label)
            if self.returned_at is not None and self.recovered is None:
                self.recovered = at - cast("int", self.started_at)
        else:
            self.rejected.append(label)

    def apply(self, event: dict[str, object]) -> None:
        at = cast("int", event["at"])
        match event["do"]:
            case "fence":
                self.fence(str(event["writer"]), at)
            case "drain":
                both = self.require(
                    "drain before both writers are fenced", ready=self.fenced == WRITERS
                )
                self.drained = both or self.drained
            case "export":
                self.exported = (
                    self.require("export before drain", ready=self.drained)
                    or self.exported
                )
            case "restore":
                if self.require("restore before export", ready=self.exported):
                    self.restores.append(cast("dict[str, str]", event["digests"]))
            case "install":
                self.install(at)
            case "reopen_github":
                self.reopen(at)
            case "repair":
                self.require("repair before GitHub writes reopen", ready=self.reopened)
            case "write":
                self.write(event, at)
            case other:
                msg = f"unknown event {other!r}"
                raise ValueError(msg)

    def report(self) -> dict[str, object]:
        if self.recovered is None:
            self.blocks.append("no accepted write after the undo")
        elif self.recovered > self.ceiling:
            self.blocks.append(f"recovered at minute {self.recovered} > {self.ceiling}")
        outcome = (
            "installed"
            if self.installed
            else "reverted"
            if self.reopened
            else "pending"
        )
        return {
            "outcome": outcome,
            "reason": self.reason,
            "epoch": self.epoch,
            "authority": self.authority,
            "recovered": self.recovered,
            "accepted": self.accepted,
            "rejected": self.rejected,
            "blocks": sorted(set(self.blocks)),
        }


def main(argv: list[str], prog: str) -> int:
    """Print the undo report; exit 2 when anything blocks the undo."""
    parser = argparse.ArgumentParser(
        prog=f"{prog} undo",
        description="Rehearse undoing the writer switch; writes no issue.",
    )
    parser.add_argument("scenario", type=Path, help="Writers, limits and timed events.")
    scenario = cast(
        "dict[str, object]",
        json.loads(parser.parse_args(argv).scenario.read_text(encoding="utf-8")),
    )
    undo = _Undo(
        str(scenario["live"]),
        str(scenario["source"]),
        cast("int", scenario["ceiling"]),
        cast("int", scenario["expiry"]),
    )
    events = cast("list[dict[str, object]]", scenario["events"])
    try:
        for event in sorted(events, key=lambda e: cast("int", e["at"])):
            undo.apply(event)
    except (KeyError, TypeError, ValueError) as exc:
        undo.blocks.append(f"bad scenario event: {exc!r}")
    result = undo.report()
    print(json.dumps(result))
    return 2 if result["blocks"] else 0
