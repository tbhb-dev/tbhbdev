"""The run host sweeps the machine once before it admits a run."""

import io
import sys
import zipfile
from contextlib import contextmanager
from typing import TYPE_CHECKING
lazy from pathlib import Path

import httpx2
import pytest

from tbhbdev.agent import admission, credentials, process_group, sweep
from tbhbdev.agent.run_host import design_report as host_design_report
from tbhbdev.agent.run_host import execution, sweep_first
from tbhbdev.agent.run_host.state import RunInterruptedError
from tbhbdev.support.github import rest as github_rest
from tbhbdev.testing.builders.agent_host_example import constant, make_run

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping

    from pytest_mock import MockerFixture

    from tbhbdev.agent.run_host.state import Run

__all__ = ["pytestmark"]

pytestmark = pytest.mark.usefixtures("host_run")
REAL_SWEEP = sweep_first.run_sweep


class Harness:
    """Record the order of the sweep and launch steps."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture) -> None:
        self.events: list[str] = []
        self.rc = 0
        self.error: Exception | None = None
        self.output = ""
        mocker.patch.object(
            sweep_first, "run_sweep", autospec=REAL_SWEEP, side_effect=REAL_SWEEP
        )
        monkeypatch.setattr(sweep, "main", self.sweep)
        monkeypatch.setattr(process_group, "launch", self.launch)
        monkeypatch.setattr(execution, "_execute", self.body)
        real = admission.reserve

        @contextmanager
        def reserve(*args: object) -> Generator[None]:
            self.events.append("reserve")
            with real(*args):  # type: ignore[arg-type]
                yield

        monkeypatch.setattr(admission, "reserve", reserve)

    def sweep(self, args: list[str], _prog: str) -> int:
        self.events.append("sweep")
        assert args == []
        sys.stdout.write(self.output)
        if self.error is not None:
            raise self.error
        return self.rc

    def launch(self, *_args: object, **_options: object) -> None:
        pytest.fail("the launch started a separate sweep program")

    def body(self, *_args: object, **_options: object) -> int:
        self.events.append("body")
        return 0


def log(run: Run) -> str:
    path = run.files.path("log")
    return path.read_text() if path.exists() else ""


@pytest.mark.parametrize("no_tools", [False, True])
def test_the_sweep_runs_once_in_process_before_admission_unless_tool_free(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    no_tools: bool,
) -> None:
    harness = Harness(monkeypatch, mocker)
    run = make_run(tmp_path, profile="scratch", repo="", no_tools=no_tools)
    assert execution.execute(run, "brief") == 0
    assert harness.events == (
        ["reserve", "body"] if no_tools else ["sweep", "reserve", "body"]
    )
    assert log(run) == ""


@pytest.mark.parametrize("no_tools", [False, True])
def test_tool_free_brief_has_no_preamble(tmp_path: Path, no_tools: bool) -> None:
    run = make_run(tmp_path, profile="scratch", repo="", no_tools=no_tools)
    brief = "  Reply with one code block.\n\n"
    execution.prepare_brief(run, tmp_path, brief, preflight_only=False)
    prompt = run.files.path("prompt").read_text()
    assert prompt.endswith(brief)
    assert (prompt == brief) is no_tools
    assert run.files.path("phase").read_text() == "brief"


@pytest.mark.parametrize("rc", [1, 2, 137])
def test_a_failing_sweep_is_logged_and_the_launch_goes_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture, rc: int
) -> None:
    harness = Harness(monkeypatch, mocker)
    harness.rc = rc
    run = make_run(tmp_path)
    assert execution.execute(run, "brief") == 0
    assert harness.events == ["sweep", "reserve", "body"]
    assert log(run) == f"sweep: exited {rc}; the launch goes on\n"


def test_a_sweep_that_raises_is_logged_and_the_launch_goes_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    harness = Harness(monkeypatch, mocker)
    harness.error = RuntimeError("sweep failed")
    run = make_run(tmp_path)
    assert execution.execute(run, "brief") == 0
    assert harness.events == ["sweep", "reserve", "body"]
    assert log(run) == "sweep: failed (RuntimeError); the launch goes on\n"


def test_what_the_sweep_stopped_is_logged_without_its_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    harness = Harness(monkeypatch, mocker)
    harness.output = "stop bazel server 7 (/base)\nsummary: ended=0 errors=0\n"
    run = make_run(tmp_path)
    assert execution.execute(run, "brief") == 0
    assert log(run) == "sweep: stop bazel server 7 (/base)\n"


def test_run_interruption_during_sweep_propagates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    harness = Harness(monkeypatch, mocker)
    harness.error = RunInterruptedError()
    run = make_run(tmp_path)
    with pytest.raises(RunInterruptedError):
        execution.execute(run, "brief")
    assert harness.events == ["sweep"]
    assert log(run) == ""


def test_preflight_does_not_sweep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    harness = Harness(monkeypatch, mocker)
    execution.execute(make_run(tmp_path), "brief", preflight_only=True)
    assert harness.events == ["body"]


def test_a_slot_full_launch_sweeps_once_and_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    run = make_run(tmp_path, max_concurrent_runs=1)
    with admission.reserve(admission.ROOT, run.host, run.request.profile, 3):
        harness = Harness(monkeypatch, mocker)
        assert execution.execute(run, "brief") == 200
    assert harness.events == ["sweep", "reserve"]
    assert "no agent slot available" in log(run)


def _pr(b: str, h: str, n: int = 1516) -> dict[str, object]:
    return {"number": n, "state": "open", "base": {"sha": b}, "head": {"sha": h}}


def _mock_design_report(
    monkeypatch: pytest.MonkeyPatch,
    *,
    auth: str | None = "example-token",
    redirect: bool = False,
    zip_entry: tuple[str, str] = ("design-report.md", "ok"),
    overrides: Mapping[str, object] | None = None,
) -> dict[str, object]:
    base, head = "a" * 40, "c" * 40
    open_pr = _pr(base, head)
    wr: dict[str, object] = {
        "id": 77,
        "event": "pull_request",
        "head_sha": head,
        "pull_requests": [
            {"number": 1516, "base": {"sha": base}, "head": {"sha": head}}
        ],
    }
    by_suffix: dict[str, object] = {
        "/pulls/1516": open_pr,
        "/pulls": [open_pr],
        "/runs": {"workflow_runs": ["bad", wr]},
        "/artifacts": {
            "artifacts": [{"id": 99, "name": "design-report", "expired": False}]
        },
        **(overrides or {}),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(*zip_entry)
    zip_bytes = buf.getvalue()

    def respond(req: httpx2.Request) -> httpx2.Response:
        if req.url.path.endswith("/zip"):
            if redirect:
                return httpx2.Response(
                    302, headers={"location": "https://example.test/zip"}
                )
            return httpx2.Response(200, content=zip_bytes)
        return httpx2.Response(
            200, json=next(v for k, v in by_suffix.items() if req.url.path.endswith(k))
        )

    def fake_get(url: object, **_kw: object) -> httpx2.Response:
        return httpx2.Response(
            200, content=zip_bytes, request=httpx2.Request("GET", str(url))
        )

    monkeypatch.setattr(credentials, "fetch_token", constant(auth))
    client = httpx2.Client(
        base_url=github_rest.ROOT, transport=httpx2.MockTransport(respond)
    )
    monkeypatch.setattr(github_rest, "client", constant(client))
    monkeypatch.setattr(httpx2, "get", fake_get)
    return open_pr


@pytest.mark.parametrize("delta", [False, True], ids=["initial", "delta"])
@pytest.mark.parametrize("go_enabled", [False, True], ids=["generic", "go"])
@pytest.mark.parametrize(
    "case",
    ["match", "missing", "wrong-base", "wrong-head", "unique-open", "ambiguous-open"],
)
def test_prepare_brief_attaches_design_report_for_review(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    delta: bool,
    go_enabled: bool,
    case: str,
) -> None:
    pr_base, base_reviewed, head = "a" * 40, "b" * 40, "c" * 40
    wt = tmp_path / "wt"
    (wt / ".git").mkdir(parents=True)
    (wt / ".git/tbhbdev-go-brief-paths").write_text("example.go\0\0example.go")
    (wt / "BUILD.bazel").write_text('py_test(name = "p")\n')
    (wt / "example.go").write_text("package example\n")
    go_attrs = {
        "tbhb.brief.go-sections": "true",
        "tbhb.brief.go-base": base_reviewed if delta else pr_base,
    }
    run = make_run(
        tmp_path,
        profile="review",
        commit=head,
        role="review",
        attributes=go_attrs if go_enabled else {},
    )
    report_body = "# CLI design report\n\n| Metric | Base | Head | Difference |"
    r_head = "0" * 40 if case == "wrong-head" else head
    r_base = "0" * 40 if case == "wrong-base" else pr_base
    open_pr = _pr(pr_base, head)
    pr_ref = {"number": 1516, "base": {"sha": r_base}, "head": {"sha": r_head}}
    wr = {
        "id": 77,
        "event": "pull_request",
        "head_sha": r_head,
        "pull_requests": [pr_ref],
    }
    extra = [_pr(pr_base, head, 1518)] if case == "ambiguous-open" else []
    _mock_design_report(
        monkeypatch,
        zip_entry=("design-report.md", report_body),
        overrides={
            "/pulls": [open_pr, *extra],
            "/runs": {"workflow_runs": [] if case == "missing" else [wr]},
        },
    )
    subj = "commit" if case.endswith("-open") else "pull request 1516"
    d_txt = f"Base-reviewed: {base_reviewed}\ngit diff {base_reviewed} {head}\n"
    text = f"Review {subj} {head}.\n{d_txt if delta else ''}"
    execution.prepare_brief(run, wt, text, preflight_only=True)
    actual = run.files.path("prompt").read_text()
    assert text in actual
    assert ("\n\n## Go " in actual) is go_enabled
    assert actual.count("### Design report\n") == 1
    head_msg = f"Missing: no matching design-report artifact for {head}."
    body = report_body if case in {"match", "unique-open"} else head_msg
    assert f"### Design report\n{body}" in actual


def test_design_report_edge_cases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    open_pr = _mock_design_report(monkeypatch)
    head = "c" * 40
    run = make_run(tmp_path, profile="review", commit=head, role="review")

    def fetch(overrides: Mapping[str, object] | None = None) -> str | None:
        _mock_design_report(monkeypatch, overrides=overrides)
        return host_design_report.fetch(run, "no pr")

    _mock_design_report(monkeypatch, auth=None)
    assert host_design_report.fetch(run, "no pr") is None
    assert host_design_report.fetch(make_run(tmp_path / "nc", commit=None), "") is None
    assert fetch({"/pulls": []}) is None
    assert fetch({"/pulls": [open_pr | {"base": {}}]}) is None
    two = [open_pr, open_pr | {"number": 1518, "head": {"sha": "0" * 40}}]
    _mock_design_report(
        monkeypatch, zip_entry=("other.md", "ok"), overrides={"/pulls": two}
    )
    assert host_design_report.fetch(run, "no pr") is None
    _mock_design_report(monkeypatch, redirect=True)
    attr_run = make_run(
        tmp_path / "a",
        profile="review",
        commit=head,
        role="review",
        attributes={"tbhb.brief.pr": "0", "tbhb.run.pr": "1516"},
    )
    assert host_design_report.fetch(attr_run, "no pr") == "ok"
    run.files.write("pr", "1516")
    expired = [{"id": 1, "name": "design-report", "expired": True}]
    assert fetch({"/artifacts": {"artifacts": expired}}) is None
    monkeypatch.setattr(host_design_report, "_MAX_REPORT_BYTES", 1)
    assert fetch() is None


@pytest.mark.parametrize(
    ("payload", "headers", "error", "message"),
    [
        ({"message": "unexpected object"}, {}, TypeError, "not a JSON list"),
        (
            [1],
            {"Link": '<https://example.test/items>; rel="next"'},
            ValueError,
            "not on GitHub",
        ),
    ],
)
def test_rest_pagination_refuses_invalid_pages(
    payload: object, headers: dict[str, str], error: type[Exception], message: str
) -> None:
    seen = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        seen.append(request.url)
        return httpx2.Response(200, json=payload, headers=headers)

    with (
        github_rest.client(
            github_rest.APP, "fake-read-value", transport=httpx2.MockTransport(respond)
        ) as client,
        pytest.raises(error, match=message),
    ):
        github_rest.paginate(client, "/items")
    assert seen == [httpx2.URL(f"{github_rest.ROOT}/items?per_page=100")]
