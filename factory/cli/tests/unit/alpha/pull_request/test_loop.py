"""Exercise the PR loop command with fake GitHub and run-record reads."""

import json
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from tbhbdev.alpha.pull_request import command, loop

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

REPO, NAME, PR = "tbhb-dev/tbhbdev", "tbhbdev", 42
HEAD, OLD = "abcd1234abcd1234", "dcba4321dcba4321"
NOW = datetime(2026, 11, 28, 17, 0, 0, tzinfo=UTC)
FIELDS = "state,headRefOid,isDraft,mergeable,reviewDecision,statusCheckRollup,reviews"
LAUNCH, NM, WAIT, MERGE = "ACT:launch_review", "NEEDS-MODEL", "WAIT", "ACT:merge"
R1, NO_CI = "launch review round 1", "CI not finished"
NO_JUDGE, BAD_REV = "no judged head recorded", "review ended badly"
OUT_MSG = "CI fix or merge-main run still out"
type _Rec = tuple[str, int | None, int] | Exception


class _Clock(datetime):
    @classmethod
    def now(cls, tz: object = None) -> datetime:  # type: ignore[override]
        del tz
        return NOW


def _chk(status: str, conc: str | None, name: str = "conclusion") -> dict[str, object]:
    return {"name": name, "status": status, "conclusion": conc}


def _rev(state: str, oid: str | None, at: str = "") -> dict[str, object]:
    commit = None if oid is None else {"oid": oid}
    return {"state": state, "submittedAt": at, "commit": commit}


def _pr(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "state": "OPEN",
        "headRefOid": HEAD,
        "isDraft": False,
        "mergeable": "MERGEABLE",
        "reviewDecision": "",
        "statusCheckRollup": [_chk("COMPLETED", "SUCCESS")],
        "reviews": [],
    }
    base.update(overrides)
    return base


def _out(kind: str, reason: str) -> str:
    return f"{kind} {NAME}#{PR} abcd1234 {reason}\n"


@dataclass
class _Env:
    monkeypatch: pytest.MonkeyPatch
    tmp_path: Path
    capsys: pytest.CaptureFixture[str]

    def fake_gh(self, out: str = "", err: str = "", rc: int = 0) -> list[list[str]]:
        seen: list[list[str]] = []

        def find(name: str, *, unwrapped: bool = False) -> str:
            del unwrapped
            return name

        def run(
            argv: list[str], *, cwd: Path | None = None, stdin: str = ""
        ) -> subprocess.CompletedProcess[str]:
            del cwd, stdin
            seen.append(list(argv))
            return subprocess.CompletedProcess(argv, rc, out, err)

        self.monkeypatch.setattr(loop.pr_tools, "find_tool", find)
        self.monkeypatch.setattr(loop.pr_tools, "run", run)
        return seen

    def fake_runs(self, records: Mapping[str, _Rec]) -> None:
        def load_cfg() -> SimpleNamespace:
            return SimpleNamespace()

        def load_meta(_cfg: object, name: str) -> SimpleNamespace:
            entry = records.get(name)
            if entry is None:
                raise FileNotFoundError(name)
            if isinstance(entry, Exception):
                raise entry
            started = (NOW - timedelta(seconds=entry[2])).isoformat()
            host = SimpleNamespace(name="h")
            return SimpleNamespace(name=name, host=host, owner="o", started=started)

        def read_run(
            _cfg: object, _host: object, target: tuple[str, str]
        ) -> SimpleNamespace:
            entry = records[target[0]]
            assert not isinstance(entry, Exception)
            phase, rc, _ = entry
            return SimpleNamespace(phase=phase, rc=rc, session=phase != "ended")

        self.monkeypatch.setattr(loop.agent_settings, "load", load_cfg)
        self.monkeypatch.setattr(loop.agent_metadata, "load", load_meta)
        self.monkeypatch.setattr(loop.agent_transport, "read", read_run)

    def run(
        self,
        *,
        pr: Mapping[str, object] | None = None,
        state: Mapping[str, object] | None = None,
        runs: Mapping[str, _Rec] | None = None,
    ) -> tuple[int, str, list[list[str]]]:
        if state is not None:
            path = self.tmp_path / "tbhbdev" / "pr-loop" / f"{NAME}-{PR}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(state))
        self.fake_runs(runs or {})
        seen = self.fake_gh(json.dumps(_pr() if pr is None else pr))
        return loop.loop(REPO, PR), self.capsys.readouterr().out, seen


@pytest.fixture
def env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> _Env:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setattr(loop, "datetime", _Clock)
    return _Env(monkeypatch, tmp_path, capsys)


def test_missing_state_starts_at_round_zero_without_writing(env: _Env) -> None:
    code, out, seen = env.run()
    assert (code, out) == (0, _out(LAUNCH, R1))
    assert seen == [["gh", "pr", "view", str(PR), "-R", REPO, "--json", FIELDS]]
    assert not (env.tmp_path / "tbhbdev").exists()


def test_cli_dispatch_wires_loop_subcommand(env: _Env) -> None:
    env.fake_runs({})
    env.fake_gh(json.dumps(_pr(state="MERGED")))
    assert command.main(["loop", REPO, str(PR)]) == 0
    assert env.capsys.readouterr().out == _out("DONE", "PR merged")


@pytest.mark.parametrize(
    ("overrides", "kind", "reason"),
    [
        ({"state": "MERGED"}, "DONE", "PR merged"),
        ({"statusCheckRollup": [_chk("IN_PROGRESS", None)]}, WAIT, NO_CI),
        ({"statusCheckRollup": [_chk("COMPLETED", "FAILURE")]}, NM, "CI FAILURE"),
        ({"isDraft": True}, "ACT:mark_ready", "mark ready"),
    ],
)
def test_printed_lines_for_each_step_kind(
    env: _Env, overrides: dict[str, object], kind: str, reason: str
) -> None:
    assert env.run(pr=_pr(**overrides))[:2] == (0, _out(kind, reason))


@pytest.mark.parametrize(
    ("state", "overrides", "runs", "expected"),
    [
        ({"rounds": 2, "extra": 1}, {}, {}, _out(LAUNCH, "launch review round 3")),
        (
            {"rounds": 3, "extra_round": 1},
            {},
            {},
            _out(LAUNCH, "launch review round 4"),
        ),
        (
            {"review_head": HEAD, "review_run": "r1"},
            {},
            {"r1": ("running", None, 300)},
            _out(WAIT, "review running"),
        ),
        (
            {"judged_head": HEAD},
            {"reviewDecision": "APPROVED"},
            {},
            _out(MERGE, "merge"),
        ),
        (
            {"judged_head": HEAD, "hold": "op"},
            {"reviewDecision": "APPROVED"},
            {},
            _out(NM, "HELD, not merged"),
        ),
        (
            {"rounds": 1, "review_head": HEAD, "review_run": "r1", "rereview": "yes"},
            {"reviewDecision": "CHANGES_REQUESTED"},
            {"r1": ("ended", 0, 600)},
            _out(LAUNCH, "launch review round 2"),
        ),
        (
            {"mm_head": HEAD},
            {"mergeable": "CONFLICTING"},
            {},
            _out(WAIT, "merge-main already attempted at this head"),
        ),
    ],
)
def test_recorded_state_keys_map_and_ignore_unknown(
    env: _Env,
    state: dict[str, object],
    overrides: dict[str, object],
    runs: dict[str, _Rec],
    expected: str,
) -> None:
    assert env.run(pr=_pr(**overrides), state=state, runs=runs)[:2] == (0, expected)


@pytest.mark.parametrize(
    ("rollup", "kind", "reason"),
    [
        (
            [
                _chk("COMPLETED", "FAILURE"),
                _chk("COMPLETED", "SUCCESS"),
                _chk("COMPLETED", "FAILURE", "lint"),
            ],
            LAUNCH,
            R1,
        ),
        (
            [_chk("COMPLETED", "SUCCESS"), _chk("COMPLETED", "FAILURE")],
            NM,
            "CI FAILURE",
        ),
        ([_chk("COMPLETED", "SUCCESS", "lint")], WAIT, NO_CI),
        ([], WAIT, NO_CI),
    ],
)
def test_ci_picks_last_conclusion_entry_or_none(
    env: _Env, rollup: list[dict[str, object]], kind: str, reason: str
) -> None:
    assert env.run(pr=_pr(statusCheckRollup=rollup))[:2] == (0, _out(kind, reason))


@pytest.mark.parametrize(
    ("reviews", "kind", "reason"),
    [
        (
            [
                _rev("APPROVED", OLD, "2026-11-28T15:00:00Z"),
                _rev("APPROVED", HEAD, "2026-11-28T16:00:00Z"),
                _rev("COMMENTED", OLD, "2026-11-28T16:30:00Z"),
            ],
            MERGE,
            "merge",
        ),
        (
            [
                _rev("APPROVED", HEAD, "2026-11-28T15:00:00Z"),
                _rev("APPROVED", OLD, "2026-11-28T16:00:00Z"),
            ],
            NM,
            NO_JUDGE,
        ),
        ([_rev("COMMENTED", HEAD)], NM, NO_JUDGE),
        ([_rev("APPROVED", None)], NM, NO_JUDGE),
    ],
)
def test_approved_at_head_checks_newest_approved_review(
    env: _Env, reviews: list[dict[str, object]], kind: str, reason: str
) -> None:
    assert env.run(pr=_pr(reviewDecision="APPROVED", reviews=reviews))[:2] == (
        0,
        _out(kind, reason),
    )


@pytest.mark.parametrize(
    ("state", "runs", "kind", "reason"),
    [
        ({"fix_run": "f1"}, {"f1": ("running", None, 120)}, WAIT, OUT_MSG),
        ({"fix_run": "f1"}, {"f1": ("ended", 0, 120)}, LAUNCH, R1),
        ({"mm_run": "m1"}, {"m1": ("shims", None, 60)}, WAIT, OUT_MSG),
        ({"mm_run": "m1"}, {}, LAUNCH, R1),
    ],
)
def test_fix_and_merge_main_runs_report_out_until_ended(
    env: _Env, state: dict[str, object], runs: dict[str, _Rec], kind: str, reason: str
) -> None:
    assert env.run(state=state, runs=runs)[:2] == (0, _out(kind, reason))


@pytest.mark.parametrize(
    ("review_run", "runs", "decision", "expected"),
    [
        (None, {}, "", _out(LAUNCH, R1)),
        ("r1", {"r1": ("running", None, 1800)}, "", _out(WAIT, "review running")),
        ("r1", {"r1": ("running", None, 1801)}, "", _out(NM, "review stalled")),
        ("r1", {"r1": ("ended", 0, 2400)}, "APPROVED", _out(MERGE, "merge")),
        (
            "r1",
            {"r1": ("ended", 0, 2400)},
            "",
            _out(NM, "review ended without a decision"),
        ),
        ("r1", {"r1": ("ended", 1, 600)}, "", _out(NM, BAD_REV)),
        ("r1", {"r1": ("ended", None, 600)}, "", _out(NM, BAD_REV)),
        ("r1", {}, "", _out(NM, BAD_REV)),
        ("r1", {"r1": ValueError("bad")}, "", _out(NM, BAD_REV)),
    ],
)
def test_review_run_phases_including_stall_line_and_unreadable(
    env: _Env,
    review_run: str | None,
    runs: dict[str, _Rec],
    decision: str,
    expected: str,
) -> None:
    state: dict[str, object] = {"review_head": HEAD}
    if review_run is not None:
        state["review_run"] = review_run
    assert env.run(pr=_pr(reviewDecision=decision), state=state, runs=runs)[:2] == (
        0,
        expected,
    )


@pytest.mark.parametrize(
    ("rc", "out", "err", "detail"),
    [
        (1, "", "gh: Not Found\n(HTTP 404)\n", "gh: Not Found (HTTP 404)"),
        (1, "", "x" * 250, "x" * 200),
        (0, "[]", "", "[]"),
    ],
)
def test_failed_gh_read_prints_needs_model(
    env: _Env, rc: int, out: str, err: str, detail: str
) -> None:
    env.fake_gh(out=out, err=err, rc=rc)
    assert loop.loop(REPO, PR) == 0
    assert (
        env.capsys.readouterr().out == f"{NM} {NAME}#{PR} gh pr view failed: {detail}\n"
    )


@pytest.mark.parametrize(
    ("bad_repo", "bad_pr"),
    [("not-a-repo", 42), ("-bad/repo", 42), ("tbhb-dev/..", 42), (REPO, 0), (REPO, -3)],
)
def test_bad_arguments_exit_64(
    capsys: pytest.CaptureFixture[str], bad_repo: str, bad_pr: int
) -> None:
    assert loop.loop(bad_repo, bad_pr) == 64
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err
