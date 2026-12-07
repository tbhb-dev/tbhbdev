"""Exercise record drafting with a fake GitHub client."""

# cspell:words adrs

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from subprocess import CalledProcessError
from typing import cast
from unittest.mock import Mock

import pytest

from tbhbdev import adr, cli
from tbhbdev.adr_decision import DECIDER_FIELD, REVERSIBILITY_FIELD, Decision
from tbhbdev.content import decision_writes as dw
from tbhbdev.content import issues as cw
from tbhbdev.content_model import Json, Refused
from tbhbdev.pull_request.frontmatter import parse_frontmatter

PROG = "tbhbdev adr"
NEW = ["new", "--from-decision", "1"]
PULL = "https://github.com/example/records/pull/17"
QUESTION = "Where should we store notes?"
OPTION = "Shared folder - easy to search"
BODY = (
    f"See {PULL} for background.\n\n## Question\n\n{QUESTION}\n\n"
    f"## Options\n\n1. Separate folders - easy to sort\n2. {OPTION}\n\n"
    "## Recommendation\n\n2\n\n## Undo\n\nMove the notes\nback.\n"
)
PRIOR = "---\r\nstatus: 'stable' # Keep this.\r\ntags: [notes]\r\n"
END = "---\r\n\r\n# Prior record\r\n"
SLUG = "cafe-store-notes-together"


class Drafts:
    def __init__(self, root: Path, capture: pytest.CaptureFixture[str]) -> None:
        self.root, self.capture = root, capture
        self.repo = "example/records"
        self.issue: Json = {
            "type": {"name": "Decision"},
            "labels": [None, {"name": "other"}, {"name": "adr"}],
            "state": "open",
            "body": BODY,
            "title": "Café: Store notes together!",
            "adrLink": "not a pull request",
            "fields": {DECIDER_FIELD: "other", REVERSIBILITY_FIELD: "two-way"},
        }

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        assert (method, path, payload) == ("GET", f"/repos/{self.repo}/issues/1", None)
        return self.issue

    def graphql(self, query: str, variables: Json) -> Json:
        pytest.fail(f"unexpected GraphQL call: {query}, {variables}")

    def run(self, *args: str) -> int:
        argv = [*NEW, "--repo", self.repo, "--dir", str(self.root), *args]
        return adr.main(argv, PROG, client=self, clock=lambda: date(2026, 4, 3))

    def refuse(self, message: str, *args: str) -> None:
        assert self.run(*args) == 1
        assert self.capture.readouterr() == ("", f"{PROG}: {message}\n")


@pytest.fixture
def drafts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> Drafts:
    unexpected = Mock(side_effect=AssertionError("unexpected real GitHub access"))
    monkeypatch.setattr(adr, "GitHubClient", unexpected)
    monkeypatch.setattr(adr, "origin_repository", unexpected)
    root = tmp_path / "records"
    root.mkdir()
    return Drafts(root, capsys)


@pytest.mark.parametrize(("old", "number"), [((), 1), ((2, 9998), 9999)])
def test_scaffold(drafts: Drafts, old: tuple[int, ...], number: int) -> None:
    for prefix in old:
        (drafts.root / f"{prefix:04d}-prior.md").touch()
    if not old:
        drafts.root = drafts.root / "nested" / "records"
    assert drafts.run() == 0
    path = drafts.root / f"{number:04d}-{SLUG}.md"
    assert drafts.capture.readouterr() == (f"{path}\n", "")
    text = path.read_text()
    title = f"{number:04d}. Café: Store notes together!"
    meta, body = parse_frontmatter(text)
    assert meta == {
        "type": "Decision Record",
        "title": title,
        "description": QUESTION,
        "tags": ["adrs", "decisions"],
        "status": "stable",
        "decided": "2026-04-03",
    }
    assert 'decided: "2026-04-03"\n' in text
    expected = f"\n# {title}\n\n## Context\n\n{QUESTION}\n\n## Decision\n\n{OPTION}\n\n"
    assert body == f"{expected}## Consequences\n\nMove the notes back.\n"


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("type", None, "issue is not a Decision"),
        ("type", {"name": "Task"}, "issue is not a Decision"),
        ("labels", [{"name": "other"}], "Decision issue lacks the adr label"),
        ("labels", None, "Decision issue lacks the adr label"),
        ("state", "closed", "Decision issue is closed"),
        ("adrLink", PULL, "Decision issue already links to a record pull request"),
        (
            "body",
            BODY + f"\r\nadrLink: {PULL}\r\n",
            "Decision issue already links to a record pull request",
        ),
    ],
)
def test_issue_refusals(drafts: Drafts, key: str, value: object, message: str) -> None:
    drafts.issue[key] = value
    drafts.refuse(message)
    assert list(drafts.root.iterdir()) == []


@pytest.mark.parametrize(
    "text",
    [None, "", BODY.replace("## Question", "## Other"), BODY.replace("\n2\n", "\n3\n")],
)
def test_parse_refuses_missing_answer(drafts: Drafts, text: str | None) -> None:
    drafts.issue["body"] = text
    with pytest.raises(Refused, match=r"required text|numbered option"):
        Decision.parse(drafts.issue)


@pytest.mark.parametrize("prior", ["", "superseded_by: 6\r\n"])
def test_supersedes(drafts: Drafts, prior: str) -> None:
    old = drafts.root / "0007-prior.md"
    old.write_bytes((PRIOR + prior + END).encode())
    old.chmod(0o640)
    assert drafts.run("--supersedes", "0007") == 0
    new = drafts.root / f"0008-{SLUG}.md"
    context = f"{QUESTION}\n\nThis record supersedes [0007](0007-prior.md)."
    assert context in new.read_text()
    expected = PRIOR.replace("'stable'", "deprecated") + "superseded_by: 8\r\n" + END
    assert old.read_bytes() == expected.encode()
    assert old.stat().st_mode & 0o777 == 0o640


@pytest.mark.parametrize("prior", ["", "---\n[]\n---\n", "---\nstatus: |\n  x\n---\n"])
def test_refuses_invalid_prior(drafts: Drafts, prior: str) -> None:
    old = drafts.root / "0007-prior.md"
    old.write_text(prior)
    drafts.refuse(
        "expected block YAML frontmatter on the replaced record", "--supersedes", "7"
    )
    assert list(drafts.root.iterdir()) == [old]


def test_missing_prior_and_rollback(
    drafts: Drafts, monkeypatch: pytest.MonkeyPatch
) -> None:
    drafts.refuse("expected one record numbered 0007, found 0", "--supersedes", "7")
    old = drafts.root / "0007-prior.md"
    old.write_bytes((PRIOR + END).encode())
    monkeypatch.setattr(Path, "replace", Mock(side_effect=OSError("replace failed")))
    drafts.refuse("replace failed", "--supersedes", "7")
    assert list(drafts.root.iterdir()) == [old]
    assert old.read_bytes() == (PRIOR + END).encode()


def test_filename_refusals(drafts: Drafts) -> None:
    path = drafts.root / f"0001-{SLUG}.md"
    path.symlink_to("missing.md")
    drafts.refuse(f"record already exists: {path}")
    assert path.readlink() == Path("missing.md")
    (drafts.root / "9999-prior.md").touch()
    drafts.refuse("no four-digit decision record numbers remain")
    drafts.issue["title"] = "?!"
    drafts.refuse("issue title needs an ASCII letter or digit for the filename")


def test_cli_defaults_and_check_findings(
    drafts: Drafts, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(drafts.root)
    drafts.issue["title"] = "Search?"
    drafts.repo = "example/other"
    monkeypatch.setattr(adr, "origin_repository", lambda: drafts.repo)
    monkeypatch.setattr(adr, "GitHubClient", lambda: drafts)
    assert cli.TOOLS["adr"] is adr.main
    assert cli.main(["adr", *NEW]) == 0
    out, err = drafts.capture.readouterr()
    assert out == "adrs/0001-search.md\n"
    assert err.startswith("Draft needs editing. Title needs at least 4 words\n")


def test_read_errors(drafts: Drafts, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        adr, "origin_repository", Mock(side_effect=SystemExit("bad origin"))
    )
    assert adr.main(NEW, PROG, client=drafts) == 1
    assert "Supply --repo OWNER/REPO" in drafts.capture.readouterr().err
    monkeypatch.setattr(
        drafts, "rest", Mock(side_effect=CalledProcessError(1, ["read"]))
    )
    drafts.refuse("cannot read Decision issue from GitHub")


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["new"],
        ["new", "--from-decision", "0"],
        [*NEW, "--repo", "invalid"],
        [*NEW, "--supersedes", "-1"],
    ],
)
def test_argument_errors(drafts: Drafts, args: list[str]) -> None:
    assert adr.main(args, PROG, client=drafts) == 2


_DECISION_REF = cw.IssueRef("example", "demo", 7)


@dataclass
class _DecisionClient:
    app: str = "tbhb-dev-agent-requests"
    actor: str = "tbhb"
    visibility: str = "private"
    other_visibility: str = "public"
    calls: list[tuple[str, str, Json | None]] = field(default_factory=list)
    issues: dict[str, Json] = field(default_factory=dict)
    prs: dict[str, Json] = field(default_factory=dict)

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        if (method, path) == ("GET", "/user"):
            return {"login": self.actor}
        if (method, path) == ("GET", "/repos/example/demo"):
            return {"visibility": self.visibility, "full_name": "example/demo"}
        if (method, path) == ("GET", "/repos/example/other"):
            return {"visibility": self.other_visibility, "full_name": "example/other"}
        if method == "GET" and "/pulls/" in path:
            return self.prs[path]
        self.calls.append((method, path, payload))
        return {
            "number": 7,
            "id": 456,
            "node_id": "ISSUE",
            **self.issues.get(path, {}),
        }

    def graphql(self, query: str, variables: Json) -> Json:
        raise AssertionError((query, variables))


@pytest.fixture
def decision_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    def _resolve(name: str, *_a: object, **_kw: object) -> str:
        return name

    def _no_scan(*_a: object, **_kw: object) -> None:
        return None

    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(cw, "git", Mock(return_value=(0, str(tmp_path))))
    monkeypatch.setattr(cw, "resolve", _resolve)
    monkeypatch.setattr(cw.secret_scan, "scan", _no_scan)
    return tmp_path


def _private_precedent_row(number: int = 1, repo: str = "example/other") -> Json:
    record: Json = {
        "id": f"decision:{number}",
        "type": "Decision",
        "status": "active",
        "decider": "Operator",
        "decided_by": "@tbhb",
        "reversible": True,
        "dates": {"decided": "2026-01-01"},
        "basis": [f"issue:{repo}#7"],
        "undo": "Restore previous behavior.",
        "links": dict[str, list[str]](),
        "authority_basis": {"kind": "operator-direct", "evidence": f"issue:{repo}#7"},
    }
    encoded = json.dumps({"version": 1, "values": record})
    return {
        "repo": repo,
        "address": f"{repo}#{number}",
        "title": "Private runtime ruling",
        "state": "closed",
        "type": "Decision",
        "labels": ["adr"],
        "body": f"Ruling body.\n\n```json tbhbdev-record\n{encoded}\n```\n",
    }


@pytest.mark.parametrize("issue_type", ["Decision", "Request"])
def test_requests_app_required_for_decision_and_request(
    issue_type: str, decision_env: Path
) -> None:
    issues_client = _DecisionClient(app="tbhb-dev-agent-issues")
    with pytest.raises(Refused, match="tbhb-dev-agent-requests"):
        cw.create_issue(
            "example/demo",
            "Need ruling",
            "Body",
            issue_type=issue_type,
            client=issues_client,
        )
    assert issues_client.calls == []

    requests_client = _DecisionClient(app="tbhb-dev-agent-requests")
    ref = cw.create_issue(
        "example/demo",
        f"Need {issue_type}",
        "Body",
        issue_type=issue_type,
        client=requests_client,
    )
    assert ref == _DECISION_REF
    entries = [
        json.loads(line)
        for line in (decision_env / "audit.jsonl").read_text().splitlines()
    ]
    assert entries[-1]["app"] == "tbhb-dev-agent-requests"


def test_propose_decision_routes_private_precedent_to_companion(
    decision_env: Path,
) -> None:
    client = _DecisionClient(visibility="public", other_visibility="private")
    precedent = _private_precedent_row(1, repo="example/other")
    spec = dw.ProposalSpec(
        private_repo="example/other",
        cites=("decision:1",),
        question_id="decision:q-1",
        snapshot_rows=[precedent],
        repo_visibilities={"example/other": "PRIVATE", "example/demo": "PUBLIC"},
    )
    receipt = cw.propose_decision(
        ("example/demo", "Runtime choice", "Which runtime?"),
        spec=spec,
        ctx=cw.TransitionContext(client=client),
    )
    assert receipt["destination"] == "example/other"
    assert receipt["question_id"] == "decision:q-1"
    assert [c[:2] for c in client.calls] == [("POST", "/repos/example/other/issues")]
    entries = [
        json.loads(line)
        for line in (decision_env / "audit.jsonl").read_text().splitlines()
    ]
    assert all(e["repo"] == "example/other" for e in entries)
    assert all(e["app"] == "tbhb-dev-agent-requests" for e in entries)


def test_propose_decision_refuses_unreadable_precedent_and_missing_route(
    decision_env: Path,
) -> None:
    _ = decision_env
    client = _DecisionClient(visibility="public", other_visibility="private")
    vis = {"example/demo": "PUBLIC", "example/other": "PRIVATE"}
    with pytest.raises(Refused, match="unreadable precedent"):
        cw.propose_decision(
            ("example/demo", "Runtime choice", "Which runtime?"),
            spec=dw.ProposalSpec(
                private_repo="example/other",
                cites=("decision:999",),
                question_id="decision:q-keep",
                snapshot_rows=[],
                repo_visibilities=vis,
            ),
            ctx=cw.TransitionContext(client=client),
        )
    assert client.calls == []

    precedent = _private_precedent_row(1, repo="example/other")
    with pytest.raises(Refused, match="missing private route"):
        cw.propose_decision(
            ("example/demo", "Runtime choice", "Which runtime?"),
            spec=dw.ProposalSpec(
                amends=("decision:1",),
                question_id="decision:q-keep",
                snapshot_rows=[precedent],
                repo_visibilities=vis,
            ),
            ctx=cw.TransitionContext(client=client),
        )
    assert client.calls == []


def test_answer_and_record_decision_lifecycle(decision_env: Path) -> None:
    proposal: Json = {
        "id": "decision:q-10",
        "question_id": "decision:q-10",
        "type": "Decision",
        "status": "proposed",
        "decider": "Operator",
        "decided_by": "pending",
        "reversible": True,
        "dates": {"decided": "2026-01-01"},
        "basis": list[str](),
        "undo": "",
        "links": dict[str, list[str]](),
    }
    encoded_proposal = json.dumps({"version": 1, "values": proposal})
    proposal_body = (
        f"## Question\n\nPick one.\n\n```json tbhbdev-record\n{encoded_proposal}\n```\n"
    )

    agent_client = _DecisionClient(
        actor="tbhbdev-agent",
        issues={
            _DECISION_REF.path: {
                "state": "open",
                "type": {"name": "Decision"},
                "labels": [{"name": "adr"}],
                "body": proposal_body,
            }
        },
        prs={"/repos/example/demo/pulls/42": {"merged": True}},
    )
    agent_ans = cw.answer_decision(
        _DECISION_REF,
        "Option A",
        undo="Revert PR",
        ctx=cw.TransitionContext(client=agent_client),
    )
    assert agent_ans["question_id"] == "decision:q-10"
    assert agent_ans["answer_id"] != "decision:q-10"
    assert agent_ans["decided_by"] == "@tbhbdev-agent"
    agent_basis = cast("dict[str, object]", agent_ans["authority_basis"])
    assert agent_basis["kind"] != "operator-direct"

    agent_patches = [c[2] for c in agent_client.calls if c[0] == "PATCH"]
    assert agent_patches[-1] is not None
    agent_client.issues[_DECISION_REF.path]["body"] = agent_patches[-1]["body"]
    with pytest.raises(Refused, match="operator authority"):
        cw.record_decision(
            _DECISION_REF,
            record_pr="example/demo#42",
            ctx=cw.TransitionContext(client=agent_client),
        )

    op_client = _DecisionClient(
        actor="tbhb",
        issues={
            _DECISION_REF.path: {
                "state": "open",
                "type": {"name": "Decision"},
                "labels": [{"name": "adr"}],
                "body": proposal_body,
            }
        },
        prs={"/repos/example/demo/pulls/42": {"merged": False, "merged_at": None}},
    )
    op_ans = cw.answer_decision(
        _DECISION_REF, "Option A", ctx=cw.TransitionContext(client=op_client)
    )
    assert op_ans["decided_by"] == "@tbhb"
    assert op_ans["authority_basis"] == {
        "kind": "operator-direct",
        "evidence": f"issue:{_DECISION_REF.issue_id}",
    }
    op_patches = [c[2] for c in op_client.calls if c[0] == "PATCH"]
    assert op_patches[-1] is not None
    op_client.issues[_DECISION_REF.path]["body"] = op_patches[-1]["body"]

    with pytest.raises(Refused, match="already been answered"):
        cw.answer_decision(
            _DECISION_REF, "Option B", ctx=cw.TransitionContext(client=op_client)
        )

    with pytest.raises(Refused, match="undo"):
        cw.record_decision(
            _DECISION_REF,
            record_pr="example/demo#42",
            ctx=cw.TransitionContext(client=op_client),
        )

    waiting = cw.record_decision(
        _DECISION_REF,
        record_pr="https://github.com/example/demo/pull/42",
        undo="Revert PR #42.",
        ctx=cw.TransitionContext(client=op_client),
    )
    assert waiting["closed"] is False
    assert waiting["status"] == "waiting"
    waiting_patches = [c[2] for c in op_client.calls if c[0] == "PATCH"]
    assert waiting_patches[-1] is not None
    op_client.issues[_DECISION_REF.path]["body"] = waiting_patches[-1]["body"]

    op_client.prs["/repos/example/demo/pulls/42"] = {
        "merged": True,
        "merged_at": "2026-01-02T00:00:00Z",
    }
    recorded = cw.record_decision(
        _DECISION_REF,
        record_pr="https://github.com/example/demo/pull/42",
        ctx=cw.TransitionContext(client=op_client),
    )
    assert recorded["closed"] is True
    assert recorded["status"] == "recorded"
    assert recorded["question_id"] == op_ans["question_id"]
    assert recorded["answer_id"] == op_ans["answer_id"]
    assert recorded["question_id"] != recorded["answer_id"]
    patch_payload = op_client.calls[-1][2]
    assert patch_payload is not None
    assert patch_payload["state"] == "closed"
    assert patch_payload["state_reason"] == "completed"
    assert (decision_env / "audit.jsonl").exists()


def test_decision_cli_propose_answer_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    audit_path = tmp_path / "audit.jsonl"
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(audit_path))

    def _no_scan(*_a: object, **_kw: object) -> None:
        return None

    monkeypatch.setattr("tbhbdev.content.issues._scan", _no_scan)

    issues: dict[str, dict[str, object]] = {}
    prs: dict[str, dict[str, object]] = {
        "/repos/example/private/pulls/9": {
            "merged": True,
            "merged_at": "2026-01-02T00:00:00Z",
        }
    }

    class FakeClient:
        app = "tbhb-dev-agent-requests"

        def configure(
            self, _repository: str, *, projects: bool = False, app: str = ""
        ) -> None:
            _ = projects
            self.app = app or "tbhb-dev-agent-issues"

        def rest(
            self, method: str, path: str, payload: dict[str, object] | None = None
        ) -> dict[str, object]:
            if method == "GET" and path == "/user":
                return {"login": "tbhb"}
            if method == "GET" and path in {
                "/repos/example/public",
                "/repos/example/private",
            }:
                name = path.rsplit("/", 1)[-1]
                return {"full_name": f"example/{name}", "visibility": name}
            if method == "POST" and path == "/repos/example/private/issues":
                assert payload is not None
                issues["/repos/example/private/issues/11"] = {
                    "number": 11,
                    "node_id": "I_11",
                    "state": "open",
                    "type": {"name": "Decision"},
                    "labels": [{"name": "adr"}],
                    "body": payload["body"],
                }
                return {"number": 11, "node_id": "I_11"}
            if method == "PATCH" and path in issues:
                assert payload is not None
                issues[path].update(payload)
                return issues[path]
            if method == "POST" and path.endswith("/comments"):
                return {"id": 99}
            return prs.get(path) or issues[path]

        def graphql(
            self, query: str, variables: dict[str, object]
        ) -> dict[str, object]:
            raise AssertionError((query, variables))

    monkeypatch.setattr("tbhbdev.content.issues.GitHubClient", FakeClient)

    with pytest.raises(SystemExit) as exc:
        cli.main(
            [
                "issue",
                "decision",
                "answer",
                "example/private#11",
                "--choice",
                "Yes",
                "--operator",
            ]
        )
    assert exc.value.code == 2
    capsys.readouterr()

    assert (
        cli.main(
            [
                "issue",
                "decision",
                "propose",
                "--repo",
                "example/private",
                "--title",
                "Use requests app",
                "--question",
                "Should we use requests app?",
                "--label",
                "adr",
                "--json",
            ]
        )
        == 0
    )
    proposed = json.loads(capsys.readouterr().out)
    assert proposed["destination"] == "example/private"
    assert proposed["issue"] == "example/private#11"

    assert (
        cli.main(
            [
                "issue",
                "decision",
                "answer",
                "example/private#11",
                "--choice",
                "Yes",
                "--undo",
                "Revert PR",
                "--json",
            ]
        )
        == 0
    )
    answered = json.loads(capsys.readouterr().out)
    assert answered["decided_by"] == "@tbhb"
    assert answered["authority_basis"]["kind"] == "operator-direct"

    assert (
        cli.main(
            [
                "issue",
                "decision",
                "record",
                "example/private#11",
                "--pr",
                "https://github.com/example/private/pull/9",
                "--json",
            ]
        )
        == 0
    )
    recorded = json.loads(capsys.readouterr().out)
    assert recorded["closed"] is True
    assert recorded["question_id"] == proposed["question_id"]
    assert recorded["answer_id"] == answered["answer_id"]
    assert recorded["question_id"] != recorded["answer_id"]
