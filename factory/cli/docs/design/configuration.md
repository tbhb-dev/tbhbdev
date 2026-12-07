---
type: Design Draft
title: Configuration sources and loader
description: Inventory of every command-line tool configuration source, the IO-free frozen models that represent them, and one loader that reads them.
tags: [design, config]
status: draft
generated:
  - role: generated
    harness: antigravity
    model: unknown
    at: "2026-12-07T01:35:00Z"
---

# Configuration sources and loader

## Summary

The command-line tool reads configuration from `tbhbdev.userconfig`, direct `XDG_*` and `Path.home()` lookups, `mise.toml` tool pins, `scan_config`, `tbhbdev.plugins` entry points, and package or repository data files. This design replaces those scattered reads with IO-free frozen data classes in `tbhbdev.config.model` and one loader in `tbhbdev.config.loader` that performs filesystem, environment, and plugin reads at command boundaries.

## Configuration sources

Each source that `factory/cli/src/tbhbdev/` reads appears below with the grep command that locates its readers.

- **User configuration (`config.toml`)**: `tbhbdev.userconfig` reads `$XDG_CONFIG_HOME/tbhbdev/config.toml` (defaulting to `.config/tbhbdev/config.toml` under the home directory) across the `[op]`, `[connect]`, `[admin]`, `[agent]`, `[analytics]`, `[gh_budget]`, `[harness]`, and `[scan]` tables. `tbhbdev.analytics.settings` also overlays `PGHOST`, `PGPORT`, `PGDATABASE`, and `PGUSER` from `os.environ`. Reader grep: `rg -n "userconfig" factory/cli/src/tbhbdev/`.
- **Base directories and home paths**: modules resolve `XDG_CONFIG_HOME`, `XDG_STATE_HOME`, `XDG_DATA_HOME`, `XDG_CACHE_HOME`, `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, and `Path.home()` independently in `agent/runfiles.py` (`state_home`), `gh_app/runtime.py`, `gh_app/shim.py`, `admin/request.py`, `content/issue_journal.py`, `content/issue_client.py`, `identity/storage.py`, `install/statusline/pin.py`, `monorepo/worktree_sweep.py`, `pinned_tools/`, `repo/bootstrap.py`, `secrets.py`, `guard/pre_push_guard.py`, and `host/command.py`. Reader grep: `rg -n "XDG_|Path\.home\(\)|expanduser" factory/cli/src/tbhbdev/`.
- **Tool pins (`mise.toml` and `pr-tool-versions.json`)**: `pinned_tools/pins.py`, `pinned_tools/resolve.py`, and `cue_runtime.py` read `[tools]` from `mise.toml` and `pr-tool-versions.json`. Reader grep: `rg -n "pinned_tools|mise\.toml" factory/cli/src/tbhbdev/`.
- **Secret scan configuration (`scan_config`)**: `scan_config/path.py` resolves `NAME.scan.toml` beside a `NAME.cli` bundle or `.config/gitleaks/private.toml` under the home directory, while `scan_config/source.py` loads `[scan] config` from 1Password or builds the public `.gitleaks.toml` extend. Reader grep: `rg -n "scan_config" factory/cli/src/tbhbdev/`.
- **Installed plugins (`tbhbdev.plugins`)**: `plugins.py` loads `tbhbdev.plugins` entry points via `importlib.metadata.entry_points` to supply named config files such as `repo-settings.toml` for `repo/bootstrap.py`. Reader grep: `rg -n "plugins\.supplied|tbhbdev\.plugins" factory/cli/src/tbhbdev/`.
- **Packaged and repository data files**: individual packages read `.github/pull-request-sections.toml` (`pull_request/body.py`), `approved_changes.toml` (`admin/request.py`), `contract.json` (`analytics/catalog.py`), `uv-receipt.toml` (`install/cli_build.py`), `repo-settings.toml` (`repo/settings.py`), review policy and `pathmap` files (`review/review_policy.py`, `monorepo/pathmap.py`), and harness config files in `install/`. Reader grep: `rg -n "tomllib\.|files\(\"tbhbdev\." factory/cli/src/tbhbdev/`.

## Target model and loader

### IO-free frozen models

Configuration models live in `tbhbdev.config.model` as `@dataclass(frozen=True, slots=True)` types. The `cli-decisions` contract in `factory/cli/pyproject.toml` covers the module so `import-linter` rejects any import of `os`, `subprocess`, `socket`, `userconfig`, `secrets`, or `runner`.

- `BaseDirs`: holds resolved `home`, `config_home`, `state_home`, `data_home`, and `cache_home` paths, constructed by a pure `resolve_base_dirs(env, home)` helper.
- `UserConfig`: holds typed, frozen sub-models for each `config.toml` table (`OpConfig`, `ConnectConfig`, `AdminConfig`, `GhBudgetConfig`, `HarnessConfig`, `ScanRefConfig`, `agent.model.Settings`, and `analytics.model.Settings`), parsed by a pure `parse_user_config(raw, env)` helper.
- `ToolPins`: holds the frozen mapping of pinned tool names to exact versions and resolved paths.
- `ScanConfig`: holds the frozen secret scan configuration text along with its content digest and rule count.
- `CliConfig`: top-level frozen record combining `base_dirs`, `user`, `pins`, and `scan`.

### Single loader

One module, `tbhbdev.config.loader`, sits at the `userconfig` layer in `cli-layers` and performs filesystem reads, `os.environ` lookups, `tomllib` parsing, and `tbhbdev.plugins` discovery.

- `load_base_dirs()` reads `os.environ` and `Path.home()` once and delegates resolution to `model.resolve_base_dirs`.
- `load_user_config(base_dirs)` reads `base_dirs.config_home / "tbhbdev" / "config.toml"` once and delegates validation to `model.parse_user_config`.
- `load_pins(repo_root, base_dirs)` and `load_scan_config(user_config, base_dirs)` replace direct `tomllib` and `Path.home()` calls in `pinned_tools` and `scan_config`.
- Command entry points call the loader at the command boundary and pass frozen model instances down to decisions and helpers, eliminating repeated `userconfig` and `XDG_*` reads.

## Migration plan

1. Add `tbhbdev.config.model` with IO-free frozen models and `tbhbdev.config.loader` with `load_base_dirs` and `load_user_config`, covered by unit tests and `import-linter`.
2. Migrate direct `XDG_*` and `Path.home()` base-directory callers (`agent/runfiles.py`, `gh_app`, `secrets`, `install`, `content`, `identity`) to `BaseDirs`.
3. Migrate `userconfig` callers across all 10 packages to `UserConfig` from `tbhbdev.config.loader`.
4. Unify `pinned_tools` and `scan_config` reads under `tbhbdev.config.loader` and retire `tbhbdev.userconfig`.
