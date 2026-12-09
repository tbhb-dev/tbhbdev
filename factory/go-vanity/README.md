# go.tbhb.dev

The Go vanity import server for `go.tbhb.dev`, a Cloudflare Worker. A module path `go.tbhb.dev/<module>` resolves to `github.com/tbhb-dev/<module>` for the modules listed in [src/vanity.ts](src/vanity.ts).

## Build and test

From the monorepo root, run:

```sh
bazelisk test --config=ci //factory/go-vanity/...
```

The tests use the TypeScript and Cloudflare rules in `lib/rules`. The
[end-to-end test](e2e/check.test.mjs) serves the Worker on a local port.

## Go module releases

CI publishes annotated tags from main. Each module starts at `v0.1.0`. Later changes to Go source or module metadata get the next patch tag under `factory/config/v*`, `factory/support/v*` or `factory/x/v*` in main's first-parent order. Docs, tests, and build files don't trigger a tag on their own.

Before enabling publication, a repository administrator restricts the `go-module-release` environment to main and stores `GO_MODULE_RELEASE_CLIENT_ID` and `GO_MODULE_RELEASE_PRIVATE_KEY` there. Use a dedicated App installed on this repository with Contents write access. Create two active tag rulesets that include `refs/tags/factory/config/v*`, `refs/tags/factory/support/v*` and `refs/tags/factory/x/v*` with no exclusions:

- Restrict creation. Put the release App on the bypass list by itself. Store the ruleset ID in `GO_MODULE_CREATION_RULESET`.
- Restrict updates and deletions with an empty bypass list. Store the ruleset ID in `GO_MODULE_IMMUTABILITY_RULESET`.

Set the IDs as repository variables. Verify that GitHub rejects creation of a matching tag by a writer outside the bypass list. Then set `GO_CONFIG_FIRST_RELEASE`, `GO_SUPPORT_FIRST_RELEASE` or `GO_X_FIRST_RELEASE` to the full approved commit hash on main. Enable config after parity checks pass and x after its first usable package merges. The next main push publishes eligible revisions from those commits. Rerun a failed job to continue from the last published tag.

Run `bazelisk test //factory/go-vanity:publish_module_test` to rehearse the sequence against a local protected remote.
