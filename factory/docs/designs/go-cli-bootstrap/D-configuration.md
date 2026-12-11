---
type: Design Appendix
title: Configuration
description: Load versioned settings once and pass typed values and their origins to each command.
tags: [cli, go, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Configuration

[Design overview](README.md)

<!-- cspell:words configtest forbidigo koanf mapstructure -->

Load one immutable snapshot. Help and version never load it. A work command loads and validates the complete configuration before doing work. The current Python source inventory is `factory/cli/docs/design/configuration.md` at `ec917d3c48cf`. The tables below assign each input to a package.

## Package ownership

| Package under `factory/config` | API and allowed edges |
| --- | --- |
| Root (`config`) | Typed settings, defaults, validation and value with origin (layer, source and key path). Construct from supplied maps or typed values. Keep fields private and copy collections on input and access. May use schema, paths, and secret. |
| `schema` | Embed the closed CUE definition and key registry. Each key records its type, default, description, owning command, secret status and any env/flag spelling. Static schema bytes and generated tables are data. CUE runs in the parity test. |
| `paths` | Resolve supplied home and environment strings to config, state, cache, data, and harness directories. Use a pure function. |
| `secret` | Parse a reference and expose its kind. An adapter with a credential store resolves it only when needed. |
| `load` | Sole importer of `koanf`, providers, TOML decoder, and `mapstructure`. Accept worktree paths or none and the replacement-file restriction from the command-line tool. Collect file, environment and changed-flag inputs, migrate versioned maps, merge, and call the root constructor. Return the snapshot or a diagnostic. |
| `configtest` | Test-only builders of synthetic snapshots. Depends on the model. File-based loader tests supply their own temporary directories. |

No runtime IO, environment, decoder, `io/fs`, `os` or `koanf` imports in any config package outside `load`. Embed the schema in the binary. The adapter at the command boundary calls `load` once and passes only the settings each domain operation needs. Check exact import edges with go-arch-lint and forbidden calls with depguard/forbidigo. [Boundaries](J-boundaries.md)

## Loading and explaining a value

1. Start with schema defaults. Overlay system, user, committed repository, repository-local and worktree files, then registered environment keys and explicitly changed flags. The [configuration standard](D-config-sources.md) defines where files live, what permissions they need, and how replacement works. The [environment reference](D-environment.md) lists the individual bindings. Missing optional files have no effect. A present unreadable or malformed file fails the load. Ignore relative `XDG` directories and use the standard's fallback for each root.
2. Decode each file once. Preserve native types and literal key segments. Upgrade supported old versions in memory before checking their keys. Treat existing unversioned Python files as the legacy version. A newer unsupported version fails with upgrade guidance. Test an old fixture through migration and a second load. Reading never rewrites a file.
3. Reject undeclared keys per layer before an override can hide them. Use exact registry names, `ErrorUnused: true`, exact name matching, and weak typing off in `mapstructure`. Merge maps by key, replace lists and scalars, keep the winning origin for each leaf. Parse environment strings by declared type and by presence. An unchanged `pflag` default never wins. Check native types per layer and cross-field rules on the final snapshot.
4. On failure report the source file (or environment name or flag), full key, reason and a concrete correction followed by `tbhbdev-next config check`. Track source lines when available. Keep secret values out of both streams and logs. `config show [KEY]` gives the effective value and source for each requested key, masking every secret. `config check` validates without resolving secrets or contacting a service.

For `cli.github_timeout`, a default of `20s`, user setting of `8s`, environment value of `6s` and supplied flag of `5s` produce `5s` with the flag as origin. Accept positive durations through `20s`. Quota defaults are 300 for `gh_budget.hourly_limit` and 1000 for `core_floor`. Accept integer zero. Analytics defaults to port 5432 and accepts 1 to 65535. A present empty `PGPORT` is invalid. Port the non-blank strings, distinct roles and owner/user check. Compare shared Python/Go fixtures for agreed values, and record deliberate differences. Python accepts relative `XDG` home and ignores extra tables. Go falls back to the standard home and rejects unknown tables, including newly added Python tables until registered. Seed a quoted dotted key inside a declared map and an array of tables to check lossless decoding.

The Go quota values and their origins in `config show` describe the request sent to the reservation helper. In an agent session, the helper also reads the operator source used by the ordinary Python shim. It enforces the smaller hourly limit and the larger core floor, preserving explicit zero. Reservation diagnostics report those enforced values and their origins. [Quota adapter](N-adapters.md)

## Port inventory

| Python input | Go owner and parity fixture |
| --- | --- |
| User TOML | Register the existing `op`, `connect`, `admin`, `agent`, `analytics`, `gh_budget`, `harness` and `scan` tables before strict checking of legacy files. Cover nested worker and host settings. Analytics alone maps `PGHOST`, `PGPORT`, `PGDATABASE` and `PGUSER`. |
| Home and `XDG` lookups | `load` supplies home and environment to `paths`. Test empty overrides, config/state/data/cache and the `CLAUDE_CONFIG_DIR` and `CODEX_HOME` overrides in an isolated home. |
| Tool pins | Read `mise.toml` as a typed pin input when the tool operation ports. |
| Scan settings | Preserve bundle-adjacent scan files, the user fallback, public gitleaks extension, and configured secret reference. Test selection and digest with synthetic inputs. |
| Plugin-supplied files | Inventory named inputs such as `repo-settings.toml`. A boundary adapter supplies the selected data until its Go port owns discovery. |
| Packaged or repo data | Port PR body sections, approved changes, analytics contract, install receipt, repo settings, review policy, path map and harness install files with their owners. These are operation inputs with their own formats. Keep them out of the precedence order for user settings. |

Use hand-written `Validate` methods with a cached CUE parity test. The measurements and alternatives are in [Validation costs](D-validation.md). [Configuration standard](Q-standards.md) · [Publication order](O-tags-and-pins.md)
