# Design: Renovate bumps for agent harness version pins

This document specifies how Renovate keeps every agent harness version pin and its platform digests up to date within a day of an upstream release, and which Ansible run installs a bumped pin on the hosts after merge.

## 1. Harness pins inventory (AC1)

| Harness | Pin files | Version fields | Digest fields and scheme | Digest provenance |
| --- | --- | --- | --- | --- |
| Codex CLI (`codex_cli`) | `ops/ansible/roles/codex_cli/defaults/main.yml` (and `meta/argument_specs.yml` `default`) | `codex_cli_version` (`x.y.z`, matching `openai/codex` tag `rust-v<version>`) | `codex_cli_sha256` and `codex_cli_host_sha256`: per-platform 64-hex SHA-256 of `codex-<platform>.tar.gz` and `codex-code-mode-host-<platform>.tar.gz` (`aarch64-apple-darwin`, `x86_64-unknown-linux-musl`, `aarch64-unknown-linux-musl`) | GitHub Releases API asset `digest` on `openai/codex` tag `rust-v<version>` (`codex-package_SHA256SUMS` does not cover these plain `.tar.gz` archives) |
| Claude Code (`claude_code`) | `ops/ansible/roles/claude_code/defaults/main.yml` (and `meta/argument_specs.yml` `default`) | `claude_code_version` (`x.y.z`) | `claude_code_sha256`: per-platform 64-hex SHA-256 of the native `claude` binary (`darwin-arm64`, `linux-x64`, `linux-arm64`) | Signed `manifest.json` (`platforms[<platform>].checksum`) at `https://downloads.claude.ai/claude-code-releases/<version>/manifest.json`, verified with `manifest.json.sig` against the Anthropic release key (`31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE`) |
| Antigravity CLI (`agy_cli`) | `ops/ansible/roles/agy_cli/defaults/main.yml` (and `meta/argument_specs.yml` `default`) | `agy_cli_version` (`x.y.z`) and `agy_cli_build` (numeric string) | `agy_cli_sha512`: per-platform 128-hex SHA-512 of `darwin-arm/cli_mac_arm64.tar.gz` (`darwin_arm64`) and `linux-x64/cli_linux_x64.tar.gz` (`linux_amd64`) | Vendor release manifests for `https://storage.googleapis.com/antigravity-public/antigravity-cli/<version>-<build>/<asset>` |
| `sandbox-runtime` (`srt`, `sandbox_runtime`) | `ops/ansible/roles/sandbox_runtime/files/package.json` and `package-lock.json` | `dependencies["@anthropic-ai/sandbox-runtime"]` | `package-lock.json` npm SRI `integrity` digests (`sha512-...`) for the package and its transitive closure; Ansible computes a 12-char SHA-256 pin digest across both files at install time | npm registry tarball integrity metadata resolved by `npm` |

Other Ansible-pinned host tools (`cue_cli`, `gitleaks` in `agent_workspace`, and macOS Python in `agent_reconverge`) are not agent harnesses and stay outside this design.

## 2. Renovate managers, post-upgrade tasks, and cadence (AC2)

### Shared cadence and policy

`lib/renovate-config/default.json5` enforces `minimumReleaseAge: "5 days"` globally, while `.github/workflows/renovate.yaml` runs on pushes to `main`, hourly on weekdays (`7 * * * 1-5`), and every two hours on weekends (`7 */2 * * 6,0`). To open a PR within a day of release:

- Each harness `packageRules` entry sets `minimumReleaseAge: null` (matching the existing `tbhb-dev/tbhbdev` preset override in `default.json5`) and uses the default `"at any time"` schedule rather than the daily `"pins"` window.
- Each rule sets `groupName` (one PR per harness) and `rebaseWhen: "conflicted"` (required by `renovate_grouping_test.py` when overriding group defaults).
- Every `postUpgradeTasks` command uses `executionMode: "branch"`, restricts writes with `fileFilters` to that role's pin files, and is matched by one anchored regex in `RENOVATE_ALLOWED_COMMANDS` in `.github/workflows/renovate.yaml` (enforced by `renovate_allowlist_test.py`).

### Per-pin manager and post-upgrade task

1. **Codex CLI (`codex_cli`)**
   - **Manager**: `customManagers` (`regex`) in `renovate.json5` matching `codex_cli_version: (?<currentValue>\d+\.\d+\.\d+)` in `ops/ansible/roles/codex_cli/defaults/main.yml`, with `datasourceTemplate: "github-releases"`, `depNameTemplate: "openai/codex"`, and `extractVersionTemplate: "^rust-v(?<version>\\d+\\.\\d+\\.\\d+)$"`.
   - **Post-upgrade task**: A repo-local updater script (allowlisted in `RENOVATE_ALLOWED_COMMANDS`, `fileFilters: ["ops/ansible/roles/codex_cli/defaults/main.yml", "ops/ansible/roles/codex_cli/meta/argument_specs.yml"]`) reads the new `codex_cli_version`, fetches the `openai/codex` release for `rust-v<version>` from `api.github.com`, reads the asset `sha256:` digests for `codex-<platform>.tar.gz` and `codex-code-mode-host-<platform>.tar.gz` across all three platforms, and rewrites `codex_cli_sha256`, `codex_cli_host_sha256`, and `argument_specs.yml` `default`. The script fails non-zero if any of the six assets lacks a SHA-256 digest.

2. **Claude Code (`claude_code`)**
   - **Manager**: `customManagers` (`regex`) in `renovate.json5` matching `claude_code_version: (?<currentValue>\d+\.\d+\.\d+)` in `ops/ansible/roles/claude_code/defaults/main.yml`, backed by either a `customDatasources` entry pointing at Anthropic's release channel (`https://downloads.claude.ai/claude-code-releases/latest`) or the `npm` datasource for `@anthropic-ai/claude-code`.
   - **Post-upgrade task**: A repo-local updater script (allowlisted in `RENOVATE_ALLOWED_COMMANDS`, `fileFilters: ["ops/ansible/roles/claude_code/defaults/main.yml", "ops/ansible/roles/claude_code/meta/argument_specs.yml"]`) downloads `manifest.json` and `manifest.json.sig` for the new version from `https://downloads.claude.ai/claude-code-releases/<version>/`, verifies the detached PGP signature against the pinned Anthropic release key (`31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE`), extracts `platforms[<platform>].checksum` for `darwin-arm64`, `linux-x64`, and `linux-arm64`, and rewrites `claude_code_sha256` and `argument_specs.yml` `default`.

3. **Antigravity CLI (`agy_cli`)**
   - **Manager**: `customManagers` (`regex`) in `renovate.json5` matching `agy_cli_version` in `ops/ansible/roles/agy_cli/defaults/main.yml`, paired with a `customDatasources` endpoint (or manifest index) that resolves the latest `<version>` and `<build>`.
   - **Post-upgrade task**: A repo-local updater script (allowlisted in `RENOVATE_ALLOWED_COMMANDS`, `fileFilters: ["ops/ansible/roles/agy_cli/defaults/main.yml", "ops/ansible/roles/agy_cli/meta/argument_specs.yml"]`) fetches both platform manifests (`darwin_arm64` and `linux_amd64`) and updates `agy_cli_version`, `agy_cli_build`, `agy_cli_sha512`, and `argument_specs.yml` `default` atomically. Prerequisite before implementation: confirm and record the vendor manifest index URL used to discover new `<version>-<build>` releases, as `ops/ansible/roles/agy_cli/README.md` references the platform manifests without committing the index URL.

4. **`sandbox-runtime` (`sandbox_runtime`)**
   - **Manager**: Built-in `npm` manager, already configured in `renovate.json5` (`matchFileNames: ["ops/ansible/roles/sandbox_runtime/files/package.json"]`, `rangeStrategy: "pin"`, `groupName: "sandbox-runtime"`, `rebaseWhen: "conflicted"`). Add `minimumReleaseAge: null` to meet the one-day SLA.
   - **Post-upgrade task**: None. Renovate's `npm` manager rewrites both `package.json` and `package-lock.json` (including all `sha512-...` SRI integrity digests) in the same branch.

## 3. Host installation after merge (AC3)

Merging a Renovate PR into `main` updates the repository pins only; `ops/ansible/playbooks/pull-linux.yml` runs the `host_pull` role alone and does not invoke the harness roles. An operator installs and activates a bumped pin on the hosts by running the Ansible playbooks from `ops/ansible/` (previewing with `--check --diff`, then applying with `--limit <node>`):

| Harness | Playbooks that install it | Activation behavior on run |
| --- | --- | --- |
| `codex_cli` | `playbooks/codex-cli.yml` (`agent_hosts:!windows`); also included in `playbooks/lab-hosts.yml`, `playbooks/lab-macos.yml`, and `playbooks/agent-accounts.yml` | `codex-cli.yml` sets `codex_cli_activate: true` (updates `~/.local/bin/codex`). The host playbooks default `codex_cli_activate: false`, staging the new version beside the old one until activated. |
| `claude_code` | `playbooks/lab-hosts.yml`, `playbooks/lab-macos.yml`, and `playbooks/agent-accounts.yml` | Defaults `claude_code_activate: true`, updating `~/.local/bin/claude` to the new verified binary. |
| `agy_cli` | `playbooks/lab-hosts.yml`, `playbooks/lab-macos.yml`, and `playbooks/agent-accounts.yml` | Invoked with `agy_cli_activate: true`; installs beside old versions and creates `~/.local/bin/agy` when that path is empty. |
| `sandbox_runtime` | `playbooks/sandbox-runtime.yml` (`agent_hosts:!windows`) | Stages `/opt/tbhbdev/sandbox-runtime/<version>-<pin_digest>/` with `npm ci --omit=dev --ignore-scripts`, verifies `srt --help` as `agent`, then switches `/opt/tbhbdev/sandbox-runtime/current` and `/usr/local/bin/srt`. |
