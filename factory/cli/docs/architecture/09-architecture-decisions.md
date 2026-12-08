---
type: Architecture Overview
title: Architecture decisions
description: Why configuration validation uses Go methods at runtime and keeps the CUE schema in parity tests.
tags: [architecture, go, validation]
status: draft
generated:
  - role: generated
    harness: antigravity
    model: unknown
    at: "2026-12-08T00:52:00Z"
---

# 9. Architecture decisions

<!-- cspell:words invopop ozzo santhosh stdlib tekuri -->

## Configuration validation

Runtime configuration validation in `factory/config` uses typed Go methods and a closed key registry instead of embedding a CUE evaluator or a reflection-based validation library. The CUE schema remains in tests to verify parity between the Go loader and the Python reader.

### Decision and rationale

`tbhbdev-next` runs on fast paths such as harness hooks and command dispatch where startup latency and binary size matter. Benchmarking five validation approaches on a single-port schema (Go 1.27.3, `darwin/arm64`, `cgo` off) showed that standard-library Go methods don't add external modules, produce the smallest binary, and perform the least package initialization work. See [Validation costs](../../../docs/designs/go-cli-bootstrap/D-validation.md) for the probe setup and measurements.

| Approach | External modules | Binary bytes | Init ms | Median spawn ms |
| --- | ---: | ---: | ---: | ---: |
| Typed Go methods (stdlib) | 0 | 1,365,826 | 0.090 | 3.635 |
| `ozzo-validation` v4.3.0 | 1 | 3,698,978 | 0.320 | 3.961 |
| `go-playground/validator` v10.28.0 | 8 | 5,309,490 | 0.893 | 4.356 |
| `invopop/jsonschema` + `santhosh-tekuri/jsonschema` | 8 | 3,928,578 | 2.760 | 6.023 |
| Embedded CUE v0.14.2 | 10 | 13,238,530 | 2.506 | 7.264 |

Using typed Go methods also gives direct control over key-specific error paths, origins, and operator fixes without mapping reflection tags or CUE evaluation errors back to TOML keys.

### Parity proof

Maintaining validation in Go alongside CUE requires keeping both in sync. Every constraint change must include a shared fixture that exercises the rule across all three implementations:

- **CUE schema**: [`analytics.cue`](../../schemas/analytics.cue) defines `#Analytics` with the key types, bounds, non-blank string rule, and distinct-role constraint.
- **Shared fixtures**: [`testdata/analytics-settings`](../../schemas/testdata/analytics-settings/valid_empty.toml) holds `valid_*.toml` and `invalid_*.toml` tables under `factory/cli/schemas/testdata/analytics-settings/`.
- **Go loader test**: `TestSharedFixtures` in [`load_test.go`](../../../config/load/load_test.go) loads each fixture through `factory/config/load` and checks that `valid_*` fixtures succeed and `invalid_*` fixtures fail.
- **Python reader test**: `test_reader_matches_shared_fixture` in [`test_config.py`](../../tests/unit/analytics/test_config.py) parses each fixture through `tbhbdev.analytics.decisions.config.parse`.
- **CUE schema test**: `test_analytics_schema_matches_shared_fixture` in [`test_content_review.py`](../../tests/integration/test_content_review.py) runs `cue vet` against `#Analytics` for each fixture.
