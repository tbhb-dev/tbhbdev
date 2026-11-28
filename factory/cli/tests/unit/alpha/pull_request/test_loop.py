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

REPO = "tbhb-dev/tbhbdev"
REPO_NAME = "tbhbdev"
PR_NUMBER = 42
HEAD = "abcd1234abcd1234abcd1234abcd1234abcd1234"
OLD_HEAD = "dcba4321dcba4321dcba4321dcba4321dcba4321"
NOW = datetime(2026, 11, 28, 17, 0, 0, tzinfo=UTC)
EXPECTED_FIELDS = (
    "state,headRefOid,isDraft,mergeable,reviewDecision,statusCheckRollup,reviews"
)

type _RunRecord = tuple[str, int | None, datetime] | Exception


class _Clock(datetime):
    @classmethod
    def now(cls, tz: object = None) -> datetime:  # type: ignore[override]
        del tz
        return NOW


def _check(
    status: str, conclusion: str | None, name: str = "conclusion"
) -> dict[str, object]:
    return {"name": name, "status": status, "conclusion": conclusion}


def _review(state: str, oid: str | None, at: str = "") -> dict[str, object]:
    commit = None if oid is None else {"oid": oid}
    return {"state": state, "submittedAt": at, "commit": commit}


def _pr(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "state": "OPEN",
        "headRefOid": HEAD,
        "isDraft": False,
        "mergeable": "MERGEABLE",
        "reviewDecision": "",
        "statusCheckRollup": [_check("COMPLETED", "SUCCESS")],
        "reviews": [],
    }
    base.update(overrides)
    return base


@dataclass
class _Env:
    monkeypatch: pytest.MonkeyPatch
    tmp_path: Path
    capsys: pytest.CaptureFixture[str]

    def fake_gh(
        self, *, stdout: str = "", stderr: str = "", returncode: int = 0
    ) -> list[list[str]]:
        seen: list[list[str]] = []

        def find_tool(name: str, *, unwrapped: bool = False) -> str:
            del unwrapped
            return name

        def run(
            argv: list[str], *, cwd: Path | None = None, stdin: str = ""
        ) -> subprocess.CompletedProcess[str]:
            del cwd, stdin
            seen.append(list(argv))
            return subprocess.CompletedProcess(argv, returncode, stdout, stderr)

        self.monkeypatch.setattr(loop.pr_tools, "find_tool", find_tool)
        self.monkeypatch.setattr(loop.pr_tools, "run", run)
        return seen

    def fake_runs(self, records: Mapping[str, _RunRecord]) -> None:
        def load_settings() -> SimpleNamespace:
            return SimpleNamespace()

        def load_metadata(_settings: object, name: str) -> SimpleNamespace:
            entry = records.get(name)
            if entry is None:
                raise FileNotFoundError(name)
            if isinstance(entry, Exception):
                raise entry
            return SimpleNamespace(
                name=name,
                host=SimpleNamespace(name="h"),
                owner="owner",
                started=entry[2].isoformat(),
            )

        def read_transport(
            _settings: object, _host: object, target: tuple[str, str]
        ) -> SimpleNamespace:
            entry = records[target[0]]
            assert not isinstance(entry, Exception)
            phase, rc, _ = entry
            return SimpleNamespace(
                phase=phase, rc=rc, launched=True, session=phase != "ended", text=""
            )

        self.monkeypatch.setattr(loop.agent_settings, "load", load_settings)
        self.monkeypatch.setattr(loop.agent_metadata, "load", load_metadata)
        self.monkeypatch.setattr(loop.agent_transport, "read", read_transport)

    def run(
        self,
        *,
        pr: Mapping[str, object] | None = None,
        state: Mapping[str, object] | None = None,
        runs: Mapping[str, _RunRecord] | None = None,
    ) -> tuple[int, str, list[list[str]]]:
        if state is not None:
            path = (
                self.tmp_path / "tbhbdev" / "pr-loop" / f"{REPO_NAME}-{PR_NUMBER}.json"
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(state))
        self.fake_runs(runs or {})
        seen = self.fake_gh(stdout=json.dumps(_pr() if pr is None else pr))
        return loop.loop(REPO, PR_NUMBER), self.capsys.readouterr().out, seen


@pytest.fixture
def env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> _Env:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setattr(loop, "datetime", _Clock)
    return _Env(monkeypatch, tmp_path, capsys)


def test_missing_state_starts_at_round_zero_without_writing(env: _Env) -> None:
    code, out, seen = env.run()
    assert (code, out) == (
        0,
        "ACT:launch_review tbhbdev#42 abcd1234 launch review round 1\n",
    )
    assert seen == [
        ["gh", "pr", "view", str(PR_NUMBER), "-R", REPO, "--json", EXPECTED_FIELDS]
    ]
    assert not (env.tmp_path / "tbhbdev").exists()


def test_cli_dispatch_wires_loop_subcommand(env: _Env) -> None:
    env.fake_runs({})
    env.fake_gh(stdout=json.dumps(_pr(state="MERGED")))
    assert command.main(["loop", REPO, str(PR_NUMBER)]) == 0
    assert env.capsys.readouterr().out == "DONE tbhbdev#42 abcd1234 PR merged\n"


@pytest.mark.parametrize(
    ("pr_overrides", "expected"),
    [
        ({"state": "MERGED"}, "DONE tbhbdev#42 abcd1234 PR merged\n"),
        (
            {"statusCheckRollup": [_check("IN_PROGRESS", None)]},
            "WAIT tbhbdev#42 abcd1234 CI not finished\n",
        ),
        (
            {"statusCheckRollup": [_check("COMPLETED", "FAILURE")]},
            "NEEDS-MODEL tbhbdev#42 abcd1234 CI FAILURE\n",
        ),
        ({"isDraft": True}, "ACT:mark_ready tbhbdev#42 abcd1234 mark ready\n"),
    ],
)
def test_printed_lines_for_done_wait_needs_model_and_act(
    env: _Env, pr_overrides: dict[str, object], expected: str
) -> None:
    assert env.run(pr=_pr(**pr_overrides))[:2] == (0, expected)


@pytest.mark.parametrize(
    ("state", "pr_overrides", "runs", "expected"),
    [
        (
            {"rounds": 2, "ignored": {"nested": True}},
            {},
            {},
            "ACT:launch_review tbhbdev#42 abcd1234 launch review round 3\n",
        ),
        (
            {"rounds": 3, "extra_round": 1},
            {},
            {},
            "ACT:launch_review tbhbdev#42 abcd1234 launch review round 4\n",
        ),
        (
            {"review_head": HEAD, "review_run": "r1"},
            {},
            {"r1": ("running", None, NOW - timedelta(minutes=5))},
            "WAIT tbhbdev#42 abcd1234 review running\n",
        ),
        (
            {"judged_head": HEAD},
            {"reviewDecision": "APPROVED"},
            {},
            "ACT:merge tbhbdev#42 abcd1234 merge\n",
        ),
        (
            {"judged_head": HEAD, "hold": "operator"},
            {"reviewDecision": "APPROVED"},
            {},
            "NEEDS-MODEL tbhbdev#42 abcd1234 HELD, not merged\n",
        ),
        (
            {"rounds": 1, "review_head": HEAD, "review_run": "r1", "rereview": "yes"},
            {"reviewDecision": "CHANGES_REQUESTED"},
            {"r1": ("ended", 0, NOW - timedelta(minutes=10))},
            "ACT:launch_review tbhbdev#42 abcd1234 launch review round 2\n",
        ),
        (
            {"mm_head": HEAD},
            {"mergeable": "CONFLICTING"},
            {},
            "WAIT tbhbdev#42 abcd1234 merge-main already attempted at this head\n",
        ),
    ],
)
def test_recorded_state_keys_map_and_ignore_unknown(
    env: _Env,
    state: dict[str, object],
    pr_overrides: dict[str, object],
    runs: dict[str, _RunRecord],
    expected: str,
) -> None:
    assert env.run(pr=_pr(**pr_overrides), state=state, runs=runs)[:2] == (0, expected)


@pytest.mark.parametrize(
    ("rollup", "expected"),
    [
        (
            [
                _check("COMPLETED", "FAILURE"),
                _check("COMPLETED", "SUCCESS"),
                _check("COMPLETED", "FAILURE", "lint"),
            ],
            "ACT:launch_review tbhbdev#42 abcd1234 launch review round 1\n",
        ),
        (
            [_check("COMPLETED", "SUCCESS"), _check("COMPLETED", "FAILURE")],
            "NEEDS-MODEL tbhbdev#42 abcd1234 CI FAILURE\n",
        ),
        (
            [_check("COMPLETED", "SUCCESS", "lint")],
            "WAIT tbhbdev#42 abcd1234 CI not finished\n",
        ),
        ([], "WAIT tbhbdev#42 abcd1234 CI not finished\n"),
    ],
)
def test_ci_picks_last_conclusion_entry_or_none(
    env: _Env, rollup: list[dict[str, object]], expected: str
) -> None:
    assert env.run(pr=_pr(statusCheckRollup=rollup))[:2] == (0, expected)


@pytest.mark.parametrize(
    ("reviews", "expected"),
    [
        (
            [
                _review("APPROVED", OLD_HEAD, "2026-11-28T15:00:00Z"),
                _review("APPROVED", HEAD, "2026-11-28T16:00:00Z"),
                _review("COMMENTED", OLD_HEAD, "2026-11-28T16:30:00Z"),
            ],
            "ACT:merge tbhbdev#42 abcd1234 merge\n",
        ),
        (
            [
                _review("APPROVED", HEAD, "2026-11-28T15:00:00Z"),
                _review("APPROVED", OLD_HEAD, "2026-11-28T16:00:00Z"),
            ],
            "NEEDS-MODEL tbhbdev#42 abcd1234 no judged head recorded\n",
        ),
        (
            [_review("COMMENTED", HEAD)],
            "NEEDS-MODEL tbhbdev#42 abcd1234 no judged head recorded\n",
        ),
        (
            [_review("APPROVED", None)],
            "NEEDS-MODEL tbhbdev#42 abcd1234 no judged head recorded\n",
        ),
    ],
)
def test_approved_at_head_checks_newest_approved_review(
    env: _Env, reviews: list[dict[str, object]], expected: str
) -> None:
    assert env.run(pr=_pr(reviewDecision="APPROVED", reviews=reviews))[:2] == (
        0,
        expected,
    )


@pytest.mark.parametrize(
    ("state", "runs", "expected"),
    [
        (
            {"fix_run": "f1"},
            {"f1": ("running", None, NOW - timedelta(minutes=2))},
            "WAIT tbhbdev#42 abcd1234 CI fix or merge-main run still out\n",
        ),
        (
            {"fix_run": "f1"},
            {"f1": ("ended", 0, NOW - timedelta(minutes=2))},
            "ACT:launch_review tbhbdev#42 abcd1234 launch review round 1\n",
        ),
        (
            {"mm_run": "m1"},
            {"m1": ("shims", None, NOW - timedelta(minutes=1))},
            "WAIT tbhbdev#42 abcd1234 CI fix or merge-main run still out\n",
        ),
        (
            {"mm_run": "m1"},
            {},
            "ACT:launch_review tbhbdev#42 abcd1234 launch review round 1\n",
        ),
    ],
)
def test_fix_and_merge_main_runs_report_out_until_ended(
    env: _Env, state: dict[str, object], runs: dict[str, _RunRecord], expected: str
) -> None:
    assert env.run(state=state, runs=runs)[:2] == (0, expected)


@pytest.mark.parametrize(
    ("review_run", "runs", "decision", "expected"),
    [
        (None, {}, "", "ACT:launch_review tbhbdev#42 abcd1234 launch review round 1\n"),
        (
            "r1",
            {"r1": ("running", None, NOW - timedelta(minutes=30))},
            "",
            "WAIT tbhbdev#42 abcd1234 review running\n",
        ),
        (
            "r1",
            {"r1": ("running", None, NOW - timedelta(minutes=30, seconds=1))},
            "",
            "NEEDS-MODEL tbhbdev#42 abcd1234 review stalled\n",
        ),
        (
            "r1",
            {"r1": ("ended", 0, NOW - timedelta(minutes=40))},
            "APPROVED",
            "ACT:merge tbhbdev#42 abcd1234 merge\n",
        ),
        (
            "r1",
            {"r1": ("ended", 0, NOW - timedelta(minutes=40))},
            "",
            "NEEDS-MODEL tbhbdev#42 abcd1234 review ended without a decision\n",
        ),
        (
            "r1",
            {"r1": ("ended", 1, NOW - timedelta(minutes=10))},
            "",
            "NEEDS-MODEL tbhbdev#42 abcd1234 review ended badly\n",
        ),
        (
            "r1",
            {"r1": ("ended", None, NOW - timedelta(minutes=10))},
            "",
            "NEEDS-MODEL tbhbdev#42 abcd1234 review ended badly\n",
        ),
        ("r1", {}, "", "NEEDS-MODEL tbhbdev#42 abcd1234 review ended badly\n"),
        (
            "r1",
            {"r1": ValueError("bad metadata")},
            "",
            "NEEDS-MODEL tbhbdev#42 abcd1234 review ended badly\n",
        ),
    ],
)
def test_review_run_phases_including_stall_line_and_unreadable(
    env: _Env,
    review_run: str | None,
    runs: dict[str, _RunRecord],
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
    ("returncode", "stdout", "stderr", "expected_detail"),
    [
        (1, "", "gh: Not Found\n(HTTP 404)\n", "gh: Not Found (HTTP 404)"),
        (1, "", "x" * 250, "x" * 200),
        (0, "[]", "", "[]"),
    ],
)
def test_failed_gh_read_prints_needs_model(
    env: _Env, returncode: int, stdout: str, stderr: str, expected_detail: str
) -> None:
    env.fake_gh(stdout=stdout, stderr=stderr, returncode=returncode)
    assert loop.loop(REPO, PR_NUMBER) == 0
    assert env.capsys.readouterr().out == (
        f"NEEDS-MODEL {REPO_NAME}#{PR_NUMBER} gh pr view failed: {expected_detail}\n"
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
