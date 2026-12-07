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

The CI workflow publishes `factory/config/v*` and `factory/x/v*` from main. Each module starts at `v0.1.0` on its approved first release commit. Later commits that change Go sources or module metadata get the next patch tag in main's first-parent order. Documentation, tests, and build files alone do not cut a tag.

Before enabling publication, a repository administrator sets up the `go-module-release` environment for main only and stores `GO_MODULE_RELEASE_CLIENT_ID` and `GO_MODULE_RELEASE_PRIVATE_KEY` there. Use a dedicated App installed on this repository with Contents write access. Create two active tag rulesets that include `refs/tags/factory/config/v*` and `refs/tags/factory/x/v*` with no exclusions:

- Restrict creation and grant bypass only to the release App. Store the ruleset ID in `GO_MODULE_CREATION_RULESET`.
- Restrict updates and deletions with an empty bypass list. Store the ruleset ID in `GO_MODULE_IMMUTABILITY_RULESET`.

Set the IDs as repository variables. Verify that a writer outside the bypass list cannot create a matching tag before setting `GO_CONFIG_FIRST_RELEASE` or `GO_X_FIRST_RELEASE` to the full approved commit SHA on main. Enable config after parity checks pass and x after its first usable package lands. The next main push reconciles releases from those commits. Rerun a failed job to resume from the last published tag.

Run `bazelisk test //factory/go-vanity:publish_module_test` to rehearse the sequence against a local protected remote.
