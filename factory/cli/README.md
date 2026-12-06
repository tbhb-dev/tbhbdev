# Shared tbhb-dev tools

The `tbhbdev` package contains commands for tbhb-dev repositories and agent sessions. It depends on the shared Bazel rules in `lib/rules` and the Python packages pinned in the workspace lock.

## Running a tool

```sh
uv run --package tbhbdev tbhbdev <tool> [args...]
```

`tbhbdev` with no arguments lists the tools. After the tool's name come that tool's own arguments, and it exits with its own codes.

To put `tbhbdev` on PATH, which the `alpha` harness and git hooks need, install it as a uv tool:

```sh
uv tool install "git+https://github.com/tbhb-dev/tbhbdev#subdirectory=factory/cli"
```

`uv tool upgrade tbhbdev` updates it. `tbhbdev --version` (or `-V`) prints `tbhbdev <version> (<identity>)`: the commit the install came from, `editable <path>` or `local <path>` for a directory install, or `unknown`.

## Tools

- `admin` makes policy-controlled GitHub administration calls and appends each action to an audit log. See [GitHub administration](docs/reference/admin.md).
- `adr new --from-decision N` drafts an architecture decision record from a GitHub Decision issue. See [Decision record commands](docs/reference/adr.md).
- `agy` records plain-answer and file-tool runs as OpenTelemetry. `record --dir DIR -- agy ARGS` writes local traces and delta metrics, and `export DIR` sends them to `OTEL_EXPORTER_OTLP_ENDPOINT`.
- `analytics` applies PostgreSQL migrations and checks the installed catalog contract.
- The library function `tbhbdev.gitleaks_check.scan_text` scans text with gitleaks and raises `ScanRefused` on a finding or a failure. See [gitleaks check](docs/reference/gitleaks-check.md).
- The library function `tbhbdev.prose_check.check_prose` runs vale, cspell and rumdl on text and raises `ProseRefused` on a finding or a failure. See [Prose check](docs/reference/prose-check.md).
- `secret` reads and manages 1Password items through the `tbhbdev.secrets` library.
- `session-archive fetch` copies each ended Codex and Claude run's session files and a manifest into `$XDG_STATE_HOME/tbhbdev/sessions/raw/RUN/`, and marks agy runs `unsupported`.
- `host` manages agent hosts from the operator's Mac.
- `issue import FILE --check` validates staged GitHub issue blocks.
- `alpha` holds the interim agent tools that the tbhb-dev repositories used to carry in `tools/interim`. They may change or go away without notice. `tbhbdev version-check` compares the installed build across hosts.

Plugins can use `tbhbdev.content.issues` to write GitHub issues and project data with secret scanning and audit logs. See [Content writes](docs/reference/content.md).

## Configure the Work project

The coordinator approves the project access, field options and views. The organization administrator applies the approved settings in GitHub and verifies access. Keep pilot access disabled during setup.

1. Save a private snapshot before changing settings. Record the current project visibility and access grants, organization field definitions and options, view layouts and filters, and project workflows and other status writers. Record which settings are absent so rollback can distinguish new settings from existing ones.
2. Create an organization-owned project named `Work` with private visibility. Set the organization base role to no access and grant access to the approved teams and people only. In the organization issue field settings, create `Work status` and `Source` as restricted single-select fields with the approved access and options. Add the organization fields to the relevant project views.
3. Save the approved views for refinement, pickup, operator queues, hierarchy and role. Apply the approved layouts, filters and grouping to each view. Use `Work status` for status filters and grouping, and check that the hierarchy view shows the intended parent and child issues.
4. Hide the project-local `Status` field from the saved views and disable its automation. Check the project workflows and external integrations for rules that write status. Leave only the approved writer for `Work status` enabled.
5. Read back project visibility and access, field IDs, view IDs, layouts, filters and option visibility. Use separate sessions for the administrator, a member with the intended access and an outside reader. As administrator, compare the result to the approved settings. As member, check the expected views and fields are available and restricted options are hidden as specified. As outside reader, check that the private project and its views, fields and options are inaccessible, including from any issue the reader can otherwise open directly.
6. Record the results for each role in a private setup record. Include the project ID, field and option IDs, view IDs, layouts, filters and access outcomes. Record denials and unavailable data with the identity used for each check. Allow the first pilot write only after all three results match the approved settings and the status writer check passes.

Use the GitHub CLI to read back the project and its fields. Set `WORK_ORG` to the organization login and `WORK_PROJECT_NUMBER` to the project number. Run these commands with the credentials for the role being checked.

```sh
gh project view "$WORK_PROJECT_NUMBER" --owner "$WORK_ORG" --format json
gh project field-list "$WORK_PROJECT_NUMBER" --owner "$WORK_ORG" --limit 100 --format json
gh api graphql --paginate -f owner="$WORK_ORG" -F number="$WORK_PROJECT_NUMBER" -f query='
  query($owner: String!, $number: Int!, $endCursor: String) {
    organization(login: $owner) {
      projectV2(number: $number) {
        views(first: 100, after: $endCursor) {
          nodes { id name layout filter }
          pageInfo { hasNextPage endCursor }
        }
      }
    }
  }'
```

Use GitHub's project and issue pages to confirm the options each role can see. A command denied because its token lacks the required capability leaves the role check inconclusive. Confirm the result in GitHub under that role before recording it.

For rollback, disable pilot access and take `Work` out of service. Restore prior settings from the saved definitions, including the previous status automation where applicable. Preserve the project items and write receipts. Verify the restored access and status writer before resuming work.

## Set organization issue descriptions

The approved descriptions are grouped by issue type and issue field. [Organization issue descriptions](org-issue-descriptions.json)

1. In GitHub organization settings, open **Issue types** and **Issue fields** as an organization administrator. Save the current description for every entry in the change record before editing. Record any blank descriptions.
2. Set **Description** for Task, Change, and Request under **Issue types** and for ID, Name, and Severity under **Issue fields**. Use the supplied text exactly.
3. Reopen each entry as an administrator and compare its description to the approved text. Use a separate member session to check the descriptions on an issue the member can access. Record the results for both roles, including any descriptions the member cannot see.
4. To roll back, restore the saved descriptions through the same organization settings. Repeat the administrator and member readbacks against the saved text.

## Agent SSH interface

`tbhbdev agent ssh-serve` is the forced command for the `agent` account. Put the controller's public key in that account's `authorized_keys` behind this prefix, with `<agent home>` replaced by its absolute home path:

```text
restrict,command="<agent home>/.local/bin/tbhbdev agent ssh-serve" ssh-ed25519 PUBLIC_KEY
```

Controllers select their key and turn off the identity agent:

```sh
ssh -i KEY -o IdentitiesOnly=yes -o IdentityAgent=none agent@HOST 'run-host NAME'
ssh -i KEY -o IdentitiesOnly=yes -o IdentityAgent=none agent@HOST 'preflight NAME'
ssh -i KEY -o IdentitiesOnly=yes -o IdentityAgent=none agent@HOST 'result NAME'
ssh -i KEY -o IdentitiesOnly=yes -o IdentityAgent=none agent@HOST 'kill NAME'
```

On macOS, the controller uses `/Library/Application Support/tbhbdev/agent-launch/id_ed25519` (`ssh_serve.MACOS_LAUNCH_KEY`). Linux uses `/etc/tbhbdev/agent-launch/id_ed25519` (`ssh_serve.LINUX_LAUNCH_KEY`). Quote the macOS path when passing it to `-i`.

`run-host NAME` and `preflight NAME` read one JSON object from stdin, at most 1 MiB:

```json
{"v": 1, "request": {"v": 2}}
```

Replace `request` with the complete existing run-host request for a public GitHub repository. Request and envelope versions are separate. Prepare `NAME.prompt` in the existing run state directory before connecting. This interface uses run-host's current prompt and configuration files. It creates `NAME.request.json` with mode `0600` under `$XDG_STATE_HOME/tbhbdev/agent-runs`, which defaults to `$HOME/.local/state/tbhbdev/agent-runs`. Each entry claims `NAME.owner` with exclusive creation before launch. An existing owner or request refuses a second run of that name.

One SSH connection remains open until the run finishes and shows run-host's normal output. Build runs use the GitHub credentials delivered to the harness to push and open pull requests.

`result NAME` prints one JSON object with `v`, `name`, `rc`, `state`, `report`, `log_tail`, `branch`, `head`, `tools_commit` and `wheel_commit`. It reads the existing run files and limits the log to its last 200 lines. While a run continues, `rc` is `null`. Missing output fields use `null`. The `branch` field names the branch verified on origin for a successful build. `tools_commit` and `wheel_commit` identify the tools checkout and installed distribution, and absent provenance prints `unknown`. Run-host records both identities in its log header.

`kill NAME` stops the recorded process group after checking its identity. A supervisor records the run's completion. For a finished run it prints `already finished` and exits with code 0.

| Exit code | Meaning |
| --- | --- |
| 0 | Successful command. |
| 2 | Refused command, account, envelope, or run data. |
| 3 | Unknown run name. |
| 4 | Branch push failed. |
| Other | The run-host exit status, including 1 for a refused run, 124 for a timeout, and 143 for an interrupted run. |

The GitHub credential (`gh`) is optional. Without it, a build run requests its GitHub token from the pull-requests App when the config sets `pull_requests_app_client_id` and `pull_requests_app_pem`, and otherwise has no GitHub credential. The `signing` setting also accepts an absolute path to an account-owned OpenSSH key file with no group or world access. Sandbox rules deny access to that path.

## Documentation

- [Documentation index](docs/index.md)
- [Config](docs/reference/config.md)
- [Analytics](docs/reference/analytics.md)
- [Secrets](docs/reference/secrets.md)
- [gitleaks check](docs/reference/gitleaks-check.md)
- [Prose check](docs/reference/prose-check.md)
- [Agent hosts](docs/reference/agent-hosts.md)
- [Plugins](docs/reference/plugins.md)
- [Alpha commands](docs/reference/alpha/commands/index.md)

## Layout

- `src/tbhbdev/` is the package. Each tool is a module there, registered in `cli.py`.
- `src/tbhbdev/alpha/` is the `alpha` package, one module for each alpha command.
- `tests/` holds the tests, one `test_<tool>.py` for each tool.

## Checks

From the repository root, run `bazelisk test //factory/cli/tests/...` for the command-line tool tests or `bazelisk run //factory/cli:coverage` for the combined branch coverage report.
