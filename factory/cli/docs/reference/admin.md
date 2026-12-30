---
description: Policy-controlled GitHub administration and audit records.
generated:
  - role: generated
    harness: codex:0.171.0
    model: openai:gpt-6.2-sol
    effort: high
    surface: exec
    session: sha-256-64:79d8eb016f84326a
    at: "2026-12-24T04:30:19Z"
status: stable
tags: [administration]
title: GitHub administration
type: Reference
---

# GitHub administration

<!-- cspell:words unarchiving -->

`tbhbdev admin` uses a fresh installation token for each REST call. The token is restricted to the endpoint's permissions and repository or organization. Connect supplies the private key through the service's reader. Callers receive the response body. They never receive credentials, including the private key or JSON Web Token (JWT). This command keeps credentials in memory without caching them.

```sh
tbhbdev admin call GET /repos/tbhb-dev/widget --reason 'inspect settings'
tbhbdev admin call PUT /repos/tbhb-dev/widget/environments/test --json request.json --reason 'create environment'
tbhbdev admin secret-repos add --org tbhb-dev --secret BUILD widget tbhb-dev/other
```

`call` requires `--reason`. Use `--json -` for standard input. `--dry-run` checks policy and writes an audit record without reading secrets or making requests. With `secret-repos add`, the command first checks for `selected` visibility. It then looks up repository IDs and adds them through the same call path. Repositories must belong to the specified organization. This subcommand defaults its reason to `add repositories to selected secret`. Use `--reason` to override it.

Set `[admin] vault` and `[admin] item` in [user config](config.md) on the host that runs the command. The `--vault` and `--item` flags override those settings. The command reads one field from Connect, the item's `private_key`. The `--app-id` flag sets the App ID for authentication and defaults to `5733271`. The `--app` flag names the App configuration.

## Key host

Because one host uses the App, one host should read its key. The default `tbhbdev admin` route reads the key only when the file `enabled` exists in the audit directory (`~/.local/state/tbhb/admin-app/enabled`) as a regular file with the caller's user ID, never a symlink. Without that file, the command fails with `credential_unavailable` before it contacts Connect. Policy refusals and dry runs still work. Other routes to Connect never check the file, among them `tbhbdev secret read`, `tbhbdev gh-app` with `--vault`, `repo/token.py` and the `TBHBDEV_TEST_TOKEN` variable. A copied marker passes on any host, and setting `XDG_STATE_HOME` or `HOME` moves the marker and the audit directory together. During its install step, the administrator VM session creates the audit directory with mode `0700`, then the file.

This file records an opt-in and grants nothing, because any process can create a file in its own home. Access control comes from the Connect token for the vault that contains the key, which just the one host has. Install the tool there with `uv tool install git+https://github.com/tbhb-dev/tbhbdev@<merged-commit>#subdirectory=factory/cli`, then create the file.

Audit records moved from `tbhbdev/admin` to `tbhb/admin-app` in the state directory. A host that logged to the old path starts a new chain.

## Policy and exits

The allowlist covers settings, protection, Actions secrets and variables, environments, self-hosted runners and runner groups, custom properties, contents, pull requests, and organization webhooks. Unknown endpoints fail closed. The policy only passes the `tbhb-dev` owner, and it never approves or merges a pull request. Protection writes can activate a ruleset with `{"enforcement":"active"}` or enable required signatures or administrator enforcement. A `POST` to a repository's `rulesets` endpoint also passes when the body creates an active branch ruleset with an empty bypass actor list. Its rules must come from the live `main` ruleset: `deletion`, `non_fast_forward`, `required_linear_history`, `required_signatures`, `pull_request` with exactly one approval, merge or squash merges only (a non-empty list of distinct `merge` and `squash`; never `rebase`), no code owner review and no required reviewer team, and `required_status_checks` that name only `conclusion`, bound to no app or to the Actions app with `integration_id` 15368. A new ruleset adds restrictions and never removes one. Security analysis settings fail closed on all repositories. Settings updates accept explicit field lists.

A repository ruleset `PUT` that policy would otherwise refuse can use an approval in the packaged `approved_changes.toml`. Send all six writable fields from the current ruleset and edit only the approved rule parameters. The lookup requires write access to see the bypass actors. Its result must identify the repository and ruleset. An unreadable or incomplete ruleset keeps the refusal. An approved write records its decision names in `approval_decisions`. Dry runs skip the lookup, so this exception cannot authorize a dry run. GitHub uses separate read and write requests, leaving a window in which concurrent edits can go undetected.

Path normalization folds names to lower case to check the policy and decodes percent escapes once. The request sends the path with its original case, which keeps a contents path such as `README.md` intact. It drops query strings and strips trailing slashes before checking for routing ambiguity. GitHub receives the path alone, except that a `GET` of the organization package listing (`/orgs/tbhb-dev/packages`) always carries `?package_type=container`, because GitHub requires a package type there and the policy reads only container packages. Encoded separators, repeated slashes, dot segments, fragments, and absolute URLs fail closed. The request uses that normalized path. Write parameters belong in JSON bodies. HTTP calls have a timeout and a 1 MiB response cap. Redirects fail closed.

Before an environment write to an existing environment, the tool reads that environment. Its reviewers must match the reviewers in the write. Its branch policy must be unset or match the policy required for that environment. A positive wait timer refuses the write, because a write would reset the timer to 0. These refusals use the `protection_weakening` code. GitHub offers only unconditional writes between the read and the write. The tool doesn't see a concurrent change in that window and accepts that risk.

For `tbhb-dev/afakt`, the `renovate-approval` environment requires empty `reviewers`, `can_admins_bypass: false`, and `{"protected_branches": false, "custom_branch_policies": true}`. The only deployment branch policy it accepts is the `main` branch. The tool accepts `PUT` for exactly two secrets in this environment, `PIN_APPROVER_CLIENT_ID` and `PIN_APPROVER_PRIVATE_KEY`, and refuses writes to those names in every other environment.

Repository creation and settings updates accept `visibility: public`, `visibility: private`, and a boolean `private` field. A create request can omit both fields and use GitHub's default visibility.

An archive-only `PATCH` to a repository (`{"archived": true}`) passes unless the repository is protected. The monorepo (`tbhb-dev/tbhbdev`) is always protected, and `[admin] protected_repositories` in [user config](config.md) adds more repositories. An unreadable or malformed config refuses archive calls as `repository_removal` and leaves other calls unaffected.

For `tbhb-dev`, use `GET /orgs/{org}/hooks` to list organization webhooks and `DELETE /orgs/{org}/hooks/{id}` to delete one by numeric ID.

A `POST` to `/orgs/tbhb-dev/hooks` creates an organization webhook. This example reads the body from standard input:

```sh
tbhbdev admin call POST /orgs/tbhb-dev/hooks --json - --reason 'create webhook' <webhook.json
```

`webhook.json` has this form, with a real secret in place of the placeholder:

```json
{
  "name": "web",
  "active": true,
  "events": ["pull_request", "push"],
  "config": {
    "url": "https://example.tbhb.dev/webhooks/github",
    "content_type": "json",
    "insecure_ssl": "0",
    "secret": "<random text of at least 32 characters>"
  }
}
```

The body and `config` accept these keys alone, and all are required. `name` is `web` and `active` is a boolean. `events` lists one or more names without repeats, each made of lowercase letters, digits and underscores, so `*` fails. `url` uses `https`, names a host below `tbhb.dev` and has a path, without a user, password, port, query or fragment. `content_type` is `json`, `insecure_ssl` is the text `"0"` and `secret` has at least 32 characters. Any other body is refused before the command reads a credential. The command replaces the secret with `[redacted]` if GitHub's response repeats it.

The policy denies editing webhooks, their configuration, deliveries and pings, and all repository webhooks.

To create a public runner group, send a `POST` with `visibility: selected` and `selected_repository_ids: [1500063928]` for `tbhb-dev/afakt`. Include the group name in a `PATCH`. GitHub rejects repository IDs on this endpoint. A `PATCH` with `visibility: selected` and no repository IDs clears the repository list. Before enabling public access or changing `selected_workflows`, the tool reads the group and its repositories. The group must have `selected` visibility and list only afakt. A concurrent change between the check and the write can escape detection.

To enable public access without replacing the workflow list, the group must already enforce these workflow restrictions. On both methods, a workflow list requires `restricted_to_workflows: true` and at least one entry. Each entry must name a YAML file under `tbhb-dev/afakt/.github/workflows/` at `@refs/heads/main`.

To restore afakt, send a bodyless `PUT` to `/orgs/tbhb-dev/actions/runner-groups/8/repositories/1500063928` or send a `PUT` with `{"selected_repository_ids":[1500063928]}` to `/orgs/tbhb-dev/actions/runner-groups/8/repositories`. Both require a live read that confirms selected visibility and the workflow restrictions above. The first also checks that the group is empty or lists only afakt. The second replaces the entire list.

For the organization and `tbhb-dev/afakt`, the fork pull request contributor approval endpoint accepts `GET` and a `PUT` with exactly `{"approval_policy":"all_external_contributors"}`.

A refusal exits 3 with its code on standard error. Usage errors exit 2. HTTP error responses exit 1 with the response body.

| Code | Meaning |
| --- | --- |
| `protection_weakening` | Protection deletion, bypass actors, an unclassified protection write, or an environment write that fails its policy. The default environment policy requires a `PUT` that lists reviewers with only `type` and `id` keys and omits `wait_timer`. The body must also state `can_admins_bypass: false` and `prevent_self_review: true`, plus the deployment branch policy `{"protected_branches": true, "custom_branch_policies": false}`. A repository `default_branch` change, `allow_auto_merge: true`, or `web_commit_signoff_required: false` also counts |
| `environment_unreadable` | An environment write where the lookup returned a status other than 200 or 404. Also a lookup whose JSON has a missing field or a malformed reviewer id or wait timer, or whose nesting is too deep. |
| `broad_visibility` | An organization secret, variable, or runner group whose visibility isn't `selected`, a new runner group that omits it, a runner group that allows public repositories outside the afakt exception, a runner group whose `restricted_to_workflows` isn't true, or a workflow selection outside the afakt exception |
| `membership_change` | Membership, invitations, collaborators, or role changes |
| `repository_removal` | Repository deletion, transfer, unarchiving, archiving together with any other field, or archiving a protected repository |
| `paid_feature` | Security analysis, larger runners, Codespaces, Copilot, billing, or spending |
| `public_visibility` | An invalid visibility value or a non-boolean `private` field when creating or updating a repository. On other writes, public visibility or `private: false` |
| `approval_or_merge` | A write to a pull request's `reviews`, or any request to its `merge` endpoint |
| `foreign_owner` | A repository or organization path whose owner isn't `tbhb-dev` |
| `ambiguous_path` | Routing ambiguity or an invalid identifier |
| `invalid_method` | Method outside `GET`, `POST`, `PUT`, `PATCH`, `DELETE` |
| `invalid_body` | Unreadable JSON, a body other than an object, or a new webhook outside the accepted form |
| `endpoint_denied` | Unknown endpoint, GraphQL, or runner registration tokens |
| `unknown_setting` | Setting outside the field allowlist |
| `audit_unavailable` | Unsafe log or failure to append or sync |
| `credential_unavailable` | Connect didn't supply a nonempty key, or the marker check failed |
| `request_failed` | Authentication, transport, or repository selection failure |
| `redirect_refused` | HTTP redirect |
| `response_too_large` | Response exceeded 1 MiB |
| `invalid_response` | Metadata lacks an object or a positive repository ID |
| `secret_not_selected` | Secret visibility differs from `selected` |
| `repository_mismatch` | Invalid repository or another organization |
| `reason_required` | Empty reason |
| `invalid_setting` | Invalid credential setting |

## Append-only audit log

The log path is `$XDG_STATE_HOME/tbhb/admin-app/calls.jsonl`, defaulting to `~/.local/state/tbhb/admin-app/calls.jsonl`. Its directory must belong to the caller with mode `0700`. Each open requires a caller-owned regular file with mode `0600` and one hard link. Symlinks fail closed. Opens always use append, create, and no-follow flags. No command edits the log. Each write holds an exclusive lock from the size snapshot through its rollback. A failed write then cuts off only its own partial line and syncs the cut. If the last line is unfinished, the next writer ends it with a newline and leaves the fragment as a line that's not JSON, so readers must skip lines that aren't valid JSON. A writer refuses a log file that another process replaced between its open and its lock. Every call syncs the log directory and each of its ancestors.

Each JSON line contains `prev`, the Secure Hash Algorithm (SHA) 256 digest of the previous line (64 zeros for the first line). Each line also contains `id`, `time` in Coordinated Universal Time (UTC), caller `uid`, `reason`, `method`, normalized `path`, `decision` (`allow` or `refuse`), `code`, HTTP `status` or null, `phase`, and `body_sha256`. The hash covers canonical JSON bytes sent to GitHub, or empty bytes for an absent body. Records never contain request bodies or credentials. Keep secrets out of reasons.

The tool doesn't verify the chain yet. A verifier could find an edit to an earlier record, because the edited line no longer matches the next `prev`. It would miss a cut at the end of the log and a changed last record. It would also miss a full rewrite that recomputes every `prev`. The off-host copy in the design draft at tbhb-dev/wiki#55 would cover those cases. Computing the head reads the log backward from the end in blocks.

Before reading credentials or making HTTP requests, the command appends and syncs a `before` record. Refusals and dry runs need only that record. An attempted call adds an `after` record with the same ID and its status or failure code. A missing second record can mean an interrupted call. An audit failure stops the command, though a failure after the request can't undo an operation GitHub already accepted.
