---
description: Shared GitHub content validation and writes for plugins.
generated:
  - role: generated
    harness: codex:0.171.0
    model: openai:gpt-6.2-sol
    effort: high
    surface: exec
    session: sha-256-64:21ed95b52a1eaffe
    at: "2026-11-27T04:18:41Z"
status: stable
tags: [plugins]
title: Content writes
type: Reference
---

# Content writes

Import issue and project writes from `tbhbdev.content.issues`.

- `create_issue(repo, title, body, *, issue_type, labels=(), fields=None, project=None, client=None)` creates an issue with its type and labels. `repo` is `owner/repo`. When given a project, it adds the issue and sets the fields after creation.
- `add_comment(ref, text, *, client=None)` posts a comment.
- `close_issue(ref, reason, *, comment=None, client=None)` accepts `completed`, `not-planned`, or `duplicate`. For `completed`, it reads the issue body and raises `Refused` for unchecked acceptance boxes. A refused checklist or comment leaves the issue open.
- `link_sub_issue(parent, child, *, client=None)` reads the child's database ID and links it to the parent, including across repositories in the organization.
- `add_to_project(ref, project, fields=None, *, client=None)` adds an issue to a Projects v2 project. `project` is the project node ID. `fields` maps field node IDs to GraphQL field values, such as `{"FIELD_ID": {"singleSelectOptionId": "OPTION_ID"}}`.

`IssueRef(owner, repo, number)` is a frozen `dataclass`. Every write accepts an injected `Client` with `rest(method, path, payload=None)` and `graphql(query, variables)` methods returning dictionaries. The default `GitHubClient` runs `gh api` with JSON input and inherits credentials from the environment. API errors propagate to the caller. Earlier successful writes remain applied if a later step fails.

## Review validation

`tbhbdev.content.review.check_review(markdown, *, metadata=None, event="", posted=False)` validates a pull request review with `CUE`. It returns an empty list on success and a diagnostic on refusal. The `cue` version is pinned in `mise.toml`; `mise install` provides it. Set `event` to check the findings against the GitHub review event. Pass `metadata` for a schema 2 review document, whose verdict maps to a GitHub event. Set `posted=True` when checking a body with its generated footer.

The body starts with Summary and ends with Verification. Findings and Suggestions are optional, in that order. GitHub records the reviewed commit in `commit_id`. Keep the commit and run details out of the review prose.

```markdown
## Summary

Warm caches can return stale values after an update.

## Findings

- F1: P1 correctness `cache.py:42` returns stale values. `Occurs when:` a caller updates a cached record.

## Suggestions

- S1: add an example for callers that share a cache.

## Verification

- Traced invalidation after an update.
- Ran cache tests with a preloaded value.
```

Summary gives the reasons in one paragraph of one or two sentences and at most 40 words. Record the verdict in the review event. Keep standalone verdict lines out of the Summary, including bare verdicts and lines prefixed with `Decision:` or `VERDICT:`.

Write all findings in the draft. Start each bullet with `F<n>: P<0-3> <kind>` and count from 1 without gaps. Use at most eight findings and at most 30 words after the kind. The kinds are `correctness`, `security`, `design`, `test`, and `docs`. Use P0 for harm or a security breach, P1 for broken basic use or correctness, P2 for debt that needs attention soon, and P3 for minor issues. P0 and P1 require `REQUEST_CHANGES`. For an inline comment, cite the changed line as `path:line`. Cite a check and its result when relevant to a whole-PR finding. Findings must describe issues beyond CI gate results.

End each P1 finding with a short `Occurs when:` clause within the word limit.

Posting moves findings on right-side diff lines to inline comments. Whole-PR findings stay in the body. If the comparison lacks the cited line, the finding stays in the body with the suffix `(not anchored: line not in the diff)`. The Findings section starts with an inline count by priority and kind and the range of inline finding numbers when any findings move. Posting numbers body findings first, followed by inline findings. The posted check accepts gaps and uses both the count and the bullets to check the event against the findings.

Use at most five Suggestions bullets. Start them with `S1:`, `S2:`, and so on without gaps. Each has at most 25 words after the prefix. Verification requires one to six unnumbered bullets of at most 20 words each, with no prefixes.

Schema 2 metadata requires `repo`, `pr`, `head_sha`, `tier` (0, 1, or 2), `verdict` (`GO` or `NO-GO`), and a `run` object with `name`, `provider`, `model`, `variant` (`a` or `b`), and `host` (a fully qualified hostname). Use a full lowercase commit hash for `head_sha`. The metadata objects reject unknown fields.

## Caller and dry run

Pass `caller` to identify the plugin in each audit entry, including nested comments and project writes. It defaults to `tbhbdev`. With the default `dry_run=False`, `create_issue` returns an `IssueRef` and other writes return `None`.

Set `dry_run=True` for a preview. The library scans text and returns the proposed payload without writing to GitHub or logging an audit entry. For `completed`, `close_issue` reads the issue body to check its acceptance boxes. Both `link_sub_issue` and `add_to_project` read the issue ID.

- Closing with a comment returns `{"comment": {"body": "..."}, "issue": {"state": "closed", "state_reason": "..."}}`.
- Adding to a project returns `add_item` with a GraphQL `query` and `variables`, plus `set_fields`, a list of GraphQL payloads. Field updates use `<created-project-item-id>` for the ID returned by the addition.
- Creating with a project returns `issue` with the REST payload and `project` with the preceding project preview. The addition uses `<created-issue-node-id>` for the ID returned by issue creation. Without a project, creation returns the REST payload directly.

## Decision records

`tbhbdev.content.decision_record` provides this validator.

```python
check_decision_record(markdown: str) -> list[str]
```

Remove the frontmatter before passing in the Markdown body. Start the body with a hash-prefixed H1 title. The validator returns a list of refusals, which is empty when the body passes.

Use at least four visible words in the title and avoid ending it with a colon or question mark. After the title, use Context and Decision as H2 headings. Follow them with an optional Options considered section and the required Consequences section. The word caps for Context, Decision, and Consequences are 150, 120, and 150 respectively. Options considered accepts up to five flat bullets of at most 25 words each. The 450-word body cap uses visible text and excludes the title and section headings. [Content model](content-model.md)

Write each paragraph on one source line, including paragraphs within bullets. Avoid starting a line with a quoted sentence. Omit tables, code blocks, and block quotes.

## Draft validation

In `tbhbdev.content.vet`, `check(draft, schemas, *, variant_schema=None, definition="#Draft", parent_type=None)` takes a normalized draft and the path to the shared `schemas` directory. It runs `cue vet --all-errors` against `#Draft` and the selected definition. A caller can supply one `CUE` file with its variant definition. The `cue` version is pinned in `mise.toml`; `mise install` provides it. [Markdown normalization](content-model.md)

The result has `refusals` and `warnings` tuples.

Each finding has a `code`, `path`, and `message`. Use `format_refusal(finding)` for the diagnostic with revision guidance or `guide(finding)` for the guidance alone. A criterion or verification item that repeats a CI gate receives a hint to describe its observable outcome.

Once `CUE` accepts an issue draft, pass the actual parent issue type. A Feature requires an Epic, and an Epic requires an Initiative.

Title shape and criteria that appear to join two checks with “and” produce warnings.

`check_close(draft)` returns a refusal per acceptance section with any unchecked task box. It recognizes the normalized headings “Acceptance” and “Acceptance criteria”, including repeats. The close check can run without `CUE`.

## Secret scan

Issue writes scan the exact title, body, and comment text with `tbhbdev.guard.secret_scan.scan`. A scan refusal blocks the write and raises `Refused` with the scanner's diagnostic. Tests use a recording client and a fake scanner.

Tool lookup finds gitleaks for the scan, which uses the current Git worktree root. Install the private gitleaks config before scanning. When the worktree has no `.gitleaks.toml`, gitleaks uses its defaults alongside the private config. GitHub must confirm the exact repository name and report it as private for the scanner to use private visibility. See [Secret scan](agent-tools/secret-scan.md) for scanner configuration.

## Audit log

Every successful REST or GraphQL write appends a JSON line to `TBHBDEV_AUDIT_LOG`, defaulting to `~/.local/state/tbhb/content-audit.jsonl`. Entries contain `time` in `UTC`, `verb`, `caller`, `repo` as `owner/repo`, `number`, and `scan`: `pass` for scanned text writes or `not-needed` for writes without text. Titles and bodies never appear in the log. Audit entries cover successful writes. A project addition and each field update get separate entries.

## Deferred work

Tech debt: `edit_issue` and `write_pr_text` follow in a second PR. Retries, rate-limit handling, sub-issue removal, project and field name lookup, destination visibility lookup, extra validation, and hostile-input handling are outside this version.

Deferred security work includes narrowing app permissions and adding guard hooks. The audit file also needs tighter permissions and concurrent write handling. An audit append can fail after GitHub has accepted a write.
