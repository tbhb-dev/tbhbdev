---
type: Standard
id: typescript-observability
practice: software-development
title: TypeScript observability standard
description: Bounded metrics, safe diagnostics, and version reporting for TypeScript Workers and browser code.
status: active
owner: tools
updated: "2026-12-11"
---

# TypeScript observability standard

<!-- cspell:words promql -->

## Purpose

Use this standard to make TypeScript programs report what they did with bounded metrics and safe diagnostics, without letting telemetry change a response.
Stable rule IDs (`typescript-observability-NNN`) let reviews and build briefs cite the same obligation as wording evolves.

## Scope

This standard applies to any TypeScript or web project in this repository or in another first-party tbhb-dev repository. It covers Workers and browser code.
The language-neutral [observability standard](observability.md) sets the signal policy, such as where logs go, how the OpenTelemetry Protocol (OTLP) exports them, and which label values a metric may take. This page adds the TypeScript practice.

No first-party TypeScript project exports OTLP today. A Worker runs on Cloudflare's network, away from the collector on each host's loopback address. The Workers record metrics in Analytics Engine and expose them for a scrape.
A TypeScript project that adds an OpenTelemetry SDK follows the observability standard for export and naming, and amends this page in the same pull request.
Browser diagnostics follow `web-026` in the [web standard](web.md).

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `typescript-observability-001` | `must` | Write each Worker metric as an Analytics Engine data point through an optional binding declared in `Env`, and skip the write when the binding is absent. | A Worker without a metrics dataset still serves, and tests run without one. [Analytics Engine](https://developers.cloudflare.com/analytics/analytics-engine/get-started/) | `tsc_test` and `vitest_test` |
| `typescript-observability-002` | `must` | Declare the allowed values of each metric dimension as a constant `as const` tuple or a string literal union, and write only those values. | A request can't create a new series, and the compiler rejects a value outside the set. See `observability-008`. | `tsc_test` and pull request review |
| `typescript-observability-003` | `must` | Keep identifiers, such as a repository, a pull request, a token, or a digest, out of metric dimensions. | Unbounded identifiers grow the series count without limit. See `observability-009`. | Pull request review |
| `typescript-observability-004` | `must` | Catch a failure to record a metric inside the recording function and let the request finish with its normal response. | Telemetry can't fail or change the work it describes. See `observability-005`. | `vitest_test` (a throwing fake binding) |
| `typescript-observability-005` | `must` | Leave test and deploy-probe traffic out of production metrics. | Checks don't inflate the counts that operators read. | `vitest_test` and pull request review |
| `typescript-observability-006` | `must` | Serve a scrape endpoint only behind its own bearer token, answer 404 when its configuration is unset, and send it with `Cache-Control: no-store`. | Only the scraper reads metrics. A Worker without metrics doesn't reveal the endpoint, and caches don't serve a stale sample. | `vitest_test` and pull request review |
| `typescript-observability-007` | `must` | Name each exposed counter `<prefix>_<quantity>_total` and each gauge `<prefix>_<quantity>` in lowercase `snake_case`, with a `# TYPE` line before its samples. | Scrapers and queries read the same names and types for every Worker. [Prometheus naming](https://prometheus.io/docs/practices/naming/) | Pull request review |
| `typescript-observability-008` | `must` | Write a Worker diagnostic with `console.warn` or `console.error` as a fixed message, without request data, headers, tokens, or exception text. | Workers logs can't leak a secret, and a sender can't forge a log line. See `observability-010`. | Pull request review |
| `typescript-observability-009` | `should` | Document each metric's name, dimensions, and an example query in the project README. | An operator can find and read a metric without opening the source. | Pull request review |

**Retired IDs (never reused)**: none.

## How it's checked

`factory/bazel-r2-cache` shows the pattern. Its `record` function writes a data point when the binding exists and the role isn't the test role. It catches a failing write and logs a fixed warning. The `/metrics` route checks a separate scrape token before it queries anything.
Unit tests pass a fake binding that records its calls, and another that throws, then assert the stored points and the unchanged response.
After a deploy, check one scrape and one query in the metrics backend, as the project README shows with a hit-ratio query.
The checks are the shared `tsc_test` and `vitest_test` targets, which run `tsc --noEmit` and `vitest run`.
Reviewers check the naming and data rules against changed files and cite the rule ID in each finding.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [TypeScript standard](typescript.md)
- [TypeScript service standard](typescript-service.md)
- [Web standard](web.md)
- [Observability standard](observability.md)
- [Go observability standard](go-observability.md)
