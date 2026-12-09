"""Rehearse the issue writer switch from a recorded scenario, writing nothing."""

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from tbhbdev import issue_undo

CANCEL_MINUTE = 25
RESTORE_MINUTE = 30
RECEIPTS = frozenset({"adapter", "retirement"})


@dataclass
class _Switch:
    """One writer epoch, its freeze, and what it accepted."""

    inventory: dict[str, object]
    epoch: int = 1
    advanced: bool = False
    frozen_at: int | None = None
    mismatch_at: int | None = None
    cancelled_at: int | None = None
    restored_at: int | None = None
    first_write_at: int | None = None
    pending: list[str] = field(default_factory=list)
    receipts: set[str] = field(default_factory=set)
    reconciled: bool = False
    accepted: list[str] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    blocks: list[str] = field(default_factory=list)

    def stop_writer(self, at: int) -> None:
        if self.frozen_at is None:
            self.frozen_at = at

    def drain(self) -> None:
        self.receipts.update(self.pending)
        self.pending.clear()

    def advance(self) -> None:
        missing = sorted(k for k, v in self.inventory.items() if v not in RECEIPTS)
        if self.advanced:
            self.blocks.append("authority already advanced")
        elif self.cancelled_at is not None or self.mismatch_at is not None:
            self.blocks.append("freeze was cancelled or mismatched")
        elif missing or self.pending or not self.reconciled:
            self.blocks.append(
                f"not ready: no receipt for {missing}, "
                f"{len(self.pending)} undrained, reconciled={self.reconciled}"
            )
        else:
            self.epoch += 1
            self.advanced = True

    def accept(self, event: dict[str, object]) -> None:
        label = f"{event['do']} {event['id']} epoch {event['epoch']}"
        (self.accepted if event["epoch"] == self.epoch else self.rejected).append(label)

    def apply(self, event: dict[str, object]) -> None:
        at = cast("int", event["at"])
        match event["do"]:
            case "stop_writer":
                self.stop_writer(at)
            case "arrive":
                self.pending.append(str(event["id"]))
                self.reconciled = False
            case "drain":
                self.drain()
            case "reconcile":
                self.reconciled = not self.pending
            case "mismatch":
                self.mismatch_at = at
            case "cancel":
                self.cancelled_at = at
            case "restore_lease":
                self.restored_at = at
            case "source_write":
                if self.restored_at is not None and self.first_write_at is None:
                    self.first_write_at = at
            case "advance":
                self.advance()
            case "claim" | "close_note":
                self.accept(event)
            case other:
                msg = f"unknown event {other!r}"
                raise ValueError(msg)

    def check_freeze(self) -> None:
        start = self.frozen_at
        if start is None or (self.cancelled_at, self.mismatch_at) == (None, None):
            return
        deadline = {
            "cancel": (self.cancelled_at, CANCEL_MINUTE),
            "lease restore": (self.restored_at, RESTORE_MINUTE),
            "first source write": (self.first_write_at, RESTORE_MINUTE),
        }
        for name, (minute, limit) in deadline.items():
            if minute is None:
                self.blocks.append(f"no {name} after the freeze")
            elif minute - start > limit:
                self.blocks.append(f"{name} at minute {minute - start} > {limit}")

    def report(self) -> dict[str, object]:
        for entry, receipt in sorted(self.inventory.items()):
            if receipt not in RECEIPTS:
                self.blocks.append(f"{entry}: no adapter or retirement receipt")
        self.check_freeze()
        start, restored = self.frozen_at, self.restored_at
        interruption = None if start is None or restored is None else restored - start
        return {
            "epoch": self.epoch,
            "advanced": self.advanced,
            "interruption": interruption,
            "receipts": sorted(self.receipts),
            "accepted": self.accepted,
            "rejected": self.rejected,
            "blocks": sorted(set(self.blocks)),
        }


def main(argv: list[str], prog: str) -> int:
    """Print the rehearsal report; exit 2 when anything blocks the switch.

    `rehearse undo <scenario>` rehearses undoing the switch instead.
    """
    if argv[:1] == ["undo"]:
        return issue_undo.main(argv[1:], f"{prog} rehearse")
    parser = argparse.ArgumentParser(
        prog=f"{prog} rehearse",
        description="Rehearse the writer switch from a scenario; writes no issue.",
    )
    parser.add_argument("scenario", type=Path, help="Inventory and timed events.")
    scenario = cast(
        "dict[str, object]",
        json.loads(parser.parse_args(argv).scenario.read_text(encoding="utf-8")),
    )
    switch = _Switch(cast("dict[str, object]", scenario["inventory"]))
    events = cast("list[dict[str, object]]", scenario["events"])
    try:
        for event in sorted(events, key=lambda e: cast("int", e["at"])):
            switch.apply(event)
    except (KeyError, TypeError, ValueError) as exc:
        switch.blocks.append(f"bad scenario event: {exc!r}")
    result = switch.report()
    print(json.dumps(result))
    return 2 if result["blocks"] else 0
