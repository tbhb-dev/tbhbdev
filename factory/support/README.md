# Shared Go support

<!-- cspell:words githubv testkit testscript -->

Shared Go code for factory tools that has no agent, host, run or issue concept belongs in `support`. The module uses the Go standard library and the shared Bazel Go rules, and never imports `factory/cli`, `factory/config` or `factory/x`.

The `testkit` package holds the shared `testscript` set-up, golden comparison, isolated home, no-terminal runner and command tree check. The package is for tests only: its Bazel targets are `testonly` and `depguard` rejects imports of it from non-test files.

## GitHub clients

Package `github` builds guarded clients for the GitHub API. REST callers use `NewReader` for `GET` and `HEAD`, or `New` for writes. Callers use `NewGraphQL` for `POST` to the GraphQL endpoint with a separate token source and quota reservation. One deadline bounds the call through the response read. A transient failure on a REST read without a body can retry with a fresh quota slot. Redirects return to the caller.

The issue journal updates a Projects v2 field with opaque project, item, and field node IDs. GitHub's REST update requires an owner, project number, and numeric item and field IDs. Go callers can send the journal's GraphQL operation using the standard library. Adopting `githubv4` would require room in the dependency budget. [REST project item updates](https://docs.github.com/en/rest/projects/items#update-project-item-for-organization)

Use a dedicated credential with Projects write access for the target organization on a GitHub App installation token, or the `project` scope on a classic personal access token. Regression tests use synthetic IDs in `projectFieldResponse`. [Projects API authentication](https://docs.github.com/en/issues/planning-and-tracking-with-projects/automating-your-project/using-the-api-to-manage-projects#authentication)

## Launch handoff

Package `handoff` places a job on the first host that admits it. It sends the job's files and a release build over a remote link, then starts the job and waits for it to begin. If the job hasn't begun by the deadline, the package gives it up. The caller passes in the admission check, the build lookup, and the remote commands. Host limits and run rules stay with the caller.
