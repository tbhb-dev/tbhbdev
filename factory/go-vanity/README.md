# go.tbhb.dev

The Go vanity import server for `go.tbhb.dev`, a Cloudflare Worker. A module path `go.tbhb.dev/<module>` resolves to `github.com/tbhb-dev/<module>` for the modules listed in [src/vanity.ts](src/vanity.ts).

## Build and test

From the monorepo root, run:

```sh
bazelisk test --config=ci //factory/go-vanity/...
```

The tests use the TypeScript and Cloudflare rules in `lib/rules`. The
[end-to-end test](e2e/check.test.mjs) serves the Worker on a local port.

## Deploys

A push to main that changes `factory/go-vanity` runs [go-vanity-deploy](../../.github/workflows/go-vanity-deploy.yml). It deploys staging and checks every module in `src/vanity.ts` for its go-import meta before the production deploy, which fails when a module doesn't answer. The `go-vanity-staging` and `go-vanity-production` environments each store their own `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` secrets and a `WORKER_URL` variable. Restrict both to main.

## Go module releases

CI publishes annotated tags from main. Each module starts at `v0.1.0`. Later changes to Go source or module metadata get the next patch tag under `factory/config/v*`, `factory/support/v*` or `factory/x/v*` in main's first-parent order. Docs, tests, and build files don't trigger a tag on their own.

Before enabling publication, a repository administrator restricts the `go-module-release` environment to main and stores `GO_MODULE_RELEASE_CLIENT_ID` and `GO_MODULE_RELEASE_PRIVATE_KEY` there. Use a dedicated App installed on this repository with Contents write access. Create two active tag rulesets that include `refs/tags/factory/config/v*`, `refs/tags/factory/support/v*` and `refs/tags/factory/x/v*` with no exclusions:

- Restrict creation. Put the release App on the bypass list by itself. Store the ruleset ID in `GO_MODULE_CREATION_RULESET`.
- Restrict updates and deletions with an empty bypass list. Store the ruleset ID in `GO_MODULE_IMMUTABILITY_RULESET`.

Set the IDs as repository variables. Verify that GitHub rejects creation of a matching tag by a writer outside the bypass list. Then set `GO_CONFIG_FIRST_RELEASE`, `GO_SUPPORT_FIRST_RELEASE` or `GO_X_FIRST_RELEASE` to the full approved commit hash on main. Enable config after parity checks pass and x after its first usable package merges. The next main push publishes eligible revisions from those commits. Rerun a failed job to continue from the last published tag.

Run `bazelisk test //factory/go-vanity:publish_module_test` to rehearse the sequence against a local protected remote.

## Component releases

Each merge to main releases the components it changed. Set the `RELEASE_COMPONENTS` repository variable to the component paths, separated by spaces. Store the credentials of a release App with Contents write access in the `component-release` environment as `COMPONENT_RELEASE_CLIENT_ID` and `COMPONENT_RELEASE_PRIVATE_KEY`. Give that App sole permission to create tags under each component's `v*` prefix. Don't list a path that another workflow tags.

[release_component.sh](release_component.sh) picks the version from the merges to main since the component's last tag that touched its path. Markdown files and test files don't count. A breaking change (`!` or a `BREAKING CHANGE:` footer) bumps the major, or the minor while the major is 0. A `feat` bumps the minor. Anything else bumps the patch. The annotated tag points at the checked-out tip of main so the release App can reuse its workflow files with Contents write access. The tag message lists the component's merged pull requests. The workflow then creates the GitHub release from that message. Rerun a failed job to continue from the last published tag.

Run `bazelisk test //factory/go-vanity:release_component_test` to rehearse the sequence against a local protected remote.
