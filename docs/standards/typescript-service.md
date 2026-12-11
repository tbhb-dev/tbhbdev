---
type: Standard
id: typescript-service
practice: software-development
title: TypeScript service standard
description: Request-serving TypeScript runs as Cloudflare Workers with typed bindings and a checked deploy path.
status: active
owner: tools
updated: "2026-12-11"
---

# TypeScript service standard

<!-- cspell:words wrangler -->

## Purpose

Use this standard to make each TypeScript program that answers requests start, route, report its version, and deploy the same way.
Stable rule IDs (`typescript-service-NNN`) let reviews and build briefs cite the same obligation as wording evolves.

## Scope

This standard applies to every Cloudflare Worker written in TypeScript in this repository or in another first-party tbhb-dev repository, such as `factory/bazel-r2-cache` and `factory/go-vanity`.

Go serves every other request in these repositories, including each backend for frontend, under the [Go service standard](go-service.md).
This page has no rules for a long-running Node server.
Cloudflare starts, checks, and stops each Worker isolate itself. The Go rules for signal handling, `/healthz` and `/readyz`, and graceful shutdown have no Worker counterpart, because a Worker has no process to signal or drain.
A static web app has no server code of its own. The [web standard](web.md) covers how a server sends its assets.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `typescript-service-001` | `must` | Export the Worker as a default object literal with a `fetch` method and check it with `satisfies ExportedHandler<Env>`. | The compiler checks the handler signature without widening the exported type. [Workers handlers](https://developers.cloudflare.com/workers/runtime-apis/handlers/fetch/) | `tsc_test` |
| `typescript-service-002` | `must` | Declare every binding the Worker reads, such as a bucket, a secret, or version metadata, as a `readonly` member of one `Env` interface. | A reader sees each external dependency in one place, and the compiler rejects a binding the code misspells. | `tsc_test` and pull request review |
| `typescript-service-003` | `must` | Keep one `wrangler.jsonc` at the project root with a pinned `compatibility_date`, `workers_dev` set to `false`, and one named block under `env` for each environment. | Each environment gets the same runtime behavior, and no Worker answers on an unplanned public hostname. [Wrangler configuration](https://developers.cloudflare.com/workers/wrangler/configuration/) | Pull request review |
| `typescript-service-004` | `must` | Build a bundle for each environment with `worker_bundle` and build them all in a `build_test`. | A configuration that fails to bundle for one environment fails the pull request, before a deploy. | `bundles_test` (`build_test` over each `worker_bundle`) |
| `typescript-service-005` | `must` | Commit the types that `wrangler types` writes and check that they match a fresh render with `worker_types_test` when the Worker uses generated binding types. | The binding types match the configuration that the deploy reads. | `worker_types_test` |
| `typescript-service-006` | `must` | Bind `version_metadata` and return the version ID in a fixed response header on every response. | A post-deploy check can tell which version answered a request. | Pull request review and the post-deploy check of `worker_deploy` |
| `typescript-service-007` | `must` | Answer an unknown path with 404 and a known path with a method it doesn't serve with 405 and an `Allow` header. | A Worker exposes only the routes it declares, and a client can tell a wrong path from a wrong method. [HTTP semantics](https://www.rfc-editor.org/rfc/rfc9110#name-405-method-not-allowed) | `vitest_test` and pull request review |
| `typescript-service-008` | `must` | Authenticate each request that reads or writes protected data before the handler touches a binding, and answer a failed check with 401. | An unauthenticated caller can't reach storage. See the [security standard](security.md). | `vitest_test` and pull request review |
| `typescript-service-009` | `must` | Read secrets only from Worker secret bindings, and keep secret names, not values, in `wrangler.jsonc` comments and the README. | A secret value never enters the repository or a build log. | gitleaks and pull request review |
| `typescript-service-010` | `must` | Deploy through `worker_deploy`, which uploads a new version at 0%, runs the pre-deploy checks against it, then moves it to 100% and runs the post-deploy checks. | A version that fails its checks never takes traffic, or the target restores the previous version. [Gradual deployments](https://developers.cloudflare.com/workers/configuration/versions-and-deployments/gradual-deployments/) | Pull request review |
| `typescript-service-011` | `should` | Keep a Node-served end-to-end check that imports the handler sources and runs them against an in-memory store. | The handler's HTTP contract runs in CI without a Cloudflare account. | The project's `e2e` `check_test` |

**Retired IDs (never reused)**: none.

## How it's checked

The `tsc_test` target checks the handler and `Env` types against the pinned `@cloudflare/workers-types`. `worker_bundle`, `worker_types_test`, and `worker_deploy` come from the shared `@tbhb_rules_cloudflare` Bazel module, which runs the pinned wrangler.
`worker_bundle` bundles each environment with the pinned wrangler (rule 004), `worker_types_test` compares the output of `wrangler types` with the committed types (rule 005), and `worker_deploy` runs `wrangler versions upload` and `wrangler versions deploy` with the checks between the two (rule 010).
Unit tests call the exported `fetch` with a constructed `Request` and a fake `Env`. They assert the status and headers, and the body where the contract defines one.
Post-deploy checks read the version header.
Reviewers check the configuration rules against the changed `wrangler.jsonc` and cite the rule ID in each finding.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [TypeScript standard](typescript.md)
- [TypeScript security standard](typescript-security.md)
- [TypeScript observability standard](typescript-observability.md)
- [TypeScript testing standard](typescript-testing.md)
- [Go service standard](go-service.md)
- [Security standard](security.md)
