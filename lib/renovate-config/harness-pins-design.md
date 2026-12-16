# Design: Renovate bumps for harness pins

This document specifies how Renovate keeps every version pin for an agent harness and its platform digests up to date within a day of an upstream release, and which Ansible run installs a bumped pin on the hosts after merge.

## 1. Harness pins inventory (AC1)

| Harness | Pin files | Version fields | Digest fields and scheme | Digest provenance |
| --- | --- | --- | --- | --- |
| Codex (`codex_cli`) | `ops/ansible/roles/codex_cli/defaults/main.yml` (and `meta/argument_specs.yml` `default`) | `codex_cli_version` (`x.y.z`, matching `openai/codex` tag `rust-v<version>`) | `codex_cli_sha256` and `codex_cli_host_sha256`: per-platform 64-hex `sha256` digests of `codex-<platform>.tar.gz` and `codex-code-mode-host-<platform>.tar.gz` (`aarch64-apple-darwin`, `x86_64-unknown-linux-musl`, `aarch64-unknown-linux-musl`) | GitHub Releases API asset `digest` on `openai/codex` tag `rust-v<version>` (`codex-package_SHA256SUMS` doesn't cover these plain `.tar.gz` archives) |
| Claude Code (`claude_code`) | `ops/ansible/roles/claude_code/defaults/main.yml` (and `meta/argument_specs.yml` `default`) | `claude_code_version` (`x.y.z`) | `claude_code_sha256`: per-platform 64-hex `sha256` digests of the native `claude` binary (`darwin-arm64`, `linux-x64`, `linux-arm64`) | Signed `manifest.json` (`platforms[<platform>].checksum`) at `https://downloads.claude.ai/claude-code-releases/<version>/manifest.json`, verified with `manifest.json.sig` against the Anthropic release key (`31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE`) |
| Antigravity (`agy_cli`) | `ops/ansible/roles/agy_cli/defaults/main.yml` (and `meta/argument_specs.yml` `default`) | `agy_cli_version` (`x.y.z`) and `agy_cli_build` (numeric string) | `agy_cli_sha512`: per-platform 128-hex `sha512` digests of `darwin-arm/cli_mac_arm64.tar.gz` (`darwin_arm64`) and `linux-x64/cli_linux_x64.tar.gz` (`linux_amd64`) | Vendor release manifests at `https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/<platform>.json` (`linux_amd64`, `darwin_arm64`) for `https://storage.googleapis.com/antigravity-public/antigravity-cli/<version>-<build>/<asset>` |
| `sandbox-runtime` (`srt`, `sandbox_runtime`) | `ops/ansible/roles/sandbox_runtime/files/package.json` and `package-lock.json` | `dependencies["@anthropic-ai/sandbox-runtime"]` | `package-lock.json` npm `integrity` digests (`sha512-...`) for the package and its transitive closure. Ansible computes a 12-character `sha256` prefix across both files at install time | Integrity metadata from the npm registry, resolved by `npm` |
| Codex Agent Client Protocol adapter (`codex_acp`) | `ops/ansible/roles/codex_acp/defaults/main.yml` | `codex_acp_version` (`x.y.z`, an npm package) | `codex_acp_integrity`: the npm `dist.integrity` `sha512-...` digest of the package tarball. The role decodes it to hex for `get_url`, and a digest mismatch fails the download | Integrity metadata from the npm registry |
| Claude Agent Client Protocol adapter (`claude_agent_acp`) | `ops/ansible/roles/claude_agent_acp/defaults/main.yml` | `claude_agent_acp_version` (`x.y.z`, an npm package) | `claude_agent_acp_integrity`: the npm `dist.integrity` `sha512-...` digest of the package tarball, checked the same way | Integrity metadata from the npm registry |

Other Ansible-pinned host tools (`cue_cli`, `gitleaks` in `agent_workspace`, and macOS Python in `agent_reconverge`) aren't agent harnesses and stay outside this design.

## 2. Renovate managers, post-upgrade tasks, and cadence (AC2)

### Shared cadence and policy

`lib/renovate-config/default.json5` enforces `minimumReleaseAge: "5 days"` globally, while `.github/workflows/renovate.yaml` runs on pushes to `main`, hourly on weekdays (`7 * * * 1-5`), and every two hours on weekends (`7 */2 * * 6,0`). To open a PR within a day of release:

- Each harness `packageRules` entry sets `minimumReleaseAge: null` (matching the existing `tbhb-dev/tbhbdev` preset override in `default.json5`) and uses the default `"at any time"` schedule rather than the daily `"pins"` window.
- Each rule sets `groupName` (one PR per harness) and `rebaseWhen: "conflicted"` (required by `renovate_grouping_test.py` when overriding group defaults).
- Every `postUpgradeTasks` command uses `executionMode: "branch"` with `fileFilters` restricted to that role's pin files. In `.github/workflows/renovate.yaml`, `RENOVATE_ALLOWED_COMMANDS` lists one anchored regular expression for each command, and `renovate_allowlist_test.py` checks that pairing.

### Per-pin manager and post-upgrade task

1. **Codex (`codex_cli`)**
   - **Manager**: `customManagers` (`regex`) in `renovate.json5` matching `codex_cli_version: (?<currentValue>\d+\.\d+\.\d+)` in `ops/ansible/roles/codex_cli/defaults/main.yml`, with `datasourceTemplate: "github-releases"`, `depNameTemplate: "openai/codex"`, and `extractVersionTemplate: "^rust-v(?<version>\\d+\\.\\d+\\.\\d+)$"`.
   - **Post-upgrade task**: a repo-local updater script (allowlisted in `RENOVATE_ALLOWED_COMMANDS`, `fileFilters: ["ops/ansible/roles/codex_cli/defaults/main.yml", "ops/ansible/roles/codex_cli/meta/argument_specs.yml"]`) reads the new `codex_cli_version` and fetches the `openai/codex` release for `rust-v<version>` from `api.github.com`. It then rewrites `codex_cli_sha256`, `codex_cli_host_sha256`, and `argument_specs.yml` `default` from the asset `sha256:` digests for `codex-<platform>.tar.gz` and `codex-code-mode-host-<platform>.tar.gz` across all three platforms. The script fails non-zero if any of the six assets lacks a digest.

2. **Claude Code (`claude_code`)**
   - **Manager**: `customManagers` (`regex`) in `renovate.json5` matching `claude_code_version: (?<currentValue>\d+\.\d+\.\d+)` in `ops/ansible/roles/claude_code/defaults/main.yml`, backed by either a `customDatasources` entry pointing at Anthropic's release channel (`https://downloads.claude.ai/claude-code-releases/latest`) or the `npm` data source for `@anthropic-ai/claude-code`.
   - **Post-upgrade task**: a repo-local updater script (allowlisted in `RENOVATE_ALLOWED_COMMANDS`, `fileFilters: ["ops/ansible/roles/claude_code/defaults/main.yml", "ops/ansible/roles/claude_code/meta/argument_specs.yml"]`) fetches `manifest.json` and `manifest.json.sig` for the new version from `https://downloads.claude.ai/claude-code-releases/<version>/` and verifies the detached signature against the pinned Anthropic release key (`31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE`). It then writes `platforms[<platform>].checksum` for `darwin-arm64`, `linux-x64`, and `linux-arm64` into `claude_code_sha256` and updates `argument_specs.yml` `default`.

3. **Antigravity (`agy_cli`)**
   - **Manager**: `customManagers` (`regex`) in `renovate.json5` matching `agy_cli_version: (?<currentValue>\d+\.\d+\.\d+)` in `ops/ansible/roles/agy_cli/defaults/main.yml`, backed by a `customDatasources` entry (`format: "json"`) pointing at `https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/linux_amd64.json` (published by `https://antigravity.google/cli/install.sh`) with a `transformTemplates` expression reading `version` (`{"releases": [{"version": version}]}`).
   - **Post-upgrade task**: a repo-local updater script (allowlisted in `RENOVATE_ALLOWED_COMMANDS`, `fileFilters: ["ops/ansible/roles/agy_cli/defaults/main.yml", "ops/ansible/roles/agy_cli/meta/argument_specs.yml"]`) fetches `https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/darwin_arm64.json` and `.../manifests/linux_amd64.json`. It verifies both manifests report the target `agy_cli_version`, extracts `<build>` from each `url` (`https://storage.googleapis.com/antigravity-public/antigravity-cli/<version>-<build>/<asset>`, failing if they differ) and `sha512` from each manifest, and updates `agy_cli_version`, `agy_cli_build`, `agy_cli_sha512`, and `argument_specs.yml` `default` atomically.

4. **`sandbox-runtime` (`sandbox_runtime`)**
   - **Manager**: built-in `npm` manager, already configured in `renovate.json5` (`matchFileNames: ["ops/ansible/roles/sandbox_runtime/files/package.json"]`, `rangeStrategy: "pin"`, `groupName: "sandbox-runtime"`, `rebaseWhen: "conflicted"`). Add `minimumReleaseAge: null` to meet the one-day target.
   - **Post-upgrade task**: none. The `npm` manager rewrites both `package.json` and `package-lock.json` (including all `sha512-...` integrity digests) in the same branch.

5. **Agent Client Protocol adapters (`codex_acp`, `claude_agent_acp`)**
   - **Manager**: one entry per role in `renovate.json5`, reading `<role>_version` from `defaults/main.yml` and checking npm.
   - **Post-upgrade task**: `refresh_release_digests.mjs` rewrites `<role>_integrity` from the registry's `dist.integrity` for the new version, in the same branch, so one pull request bumps both together.

## 3. Host installation after merge (AC3)

Merging a Renovate PR into `main` updates the repository pins. `ops/ansible/playbooks/pull-linux.yml` and `ops/ansible/playbooks/pull-macos.yml` apply the agent-account harness and adapter roles from the promoted host-pull ref, and an operator can also install and activate a bumped pin directly with the Ansible playbooks under `ops/ansible/` (previewing with `--check --diff`, then applying with `--limit <node>`). On existing hosts where `~/.local/bin/agy` already exists, `agy_cli` preserves the existing file or symlink instead of replacing it, so the operator must remove `~/.local/bin/agy` before re-running the playbook (or update the symlink as `agent` with `ln -sfn ~/.local/share/agy/<version>/antigravity ~/.local/bin/agy`) to activate the new version:

| Harness | Playbooks that install it | Activation behavior on run |
| --- | --- | --- |
| `codex_cli` | `playbooks/codex-cli.yml` (`agent_hosts:!windows`), plus `playbooks/lab-hosts.yml`, `playbooks/lab-macos.yml`, and `playbooks/agent-accounts.yml` | `codex-cli.yml` sets `codex_cli_activate: true` (updates `~/.local/bin/codex`). The host playbooks default `codex_cli_activate: false`, staging the new version beside the old one until activated. |
| `claude_code` | `playbooks/lab-hosts.yml`, `playbooks/lab-macos.yml`, and `playbooks/agent-accounts.yml` | Defaults `claude_code_activate: true`, updating `~/.local/bin/claude` to the new verified binary. |
| `agy_cli` | `playbooks/lab-hosts.yml`, `playbooks/lab-macos.yml`, and `playbooks/agent-accounts.yml` | Invoked with `agy_cli_activate: true`. It installs `~/.local/share/agy/<version>/antigravity` beside old versions and creates `~/.local/bin/agy` when that path is empty. Any existing file or symlink at `~/.local/bin/agy` stays in place until removed or re-linked by the operator. |
| `sandbox_runtime` | `playbooks/sandbox-runtime.yml` (`agent_hosts:!windows`) | Stages `/opt/tbhbdev/sandbox-runtime/<version>-<pin_digest>/` with `npm ci --omit=dev --ignore-scripts`, verifies `srt --help` as `agent`, then switches `/opt/tbhbdev/sandbox-runtime/current` and `/usr/local/bin/srt`. |
| `codex_acp`, `claude_agent_acp` | The same five host playbooks run both roles after `agent_account`: `playbooks/agent-accounts.yml`, `lab-hosts.yml`, `lab-macos.yml`, `pull-linux.yml`, and `pull-macos.yml` | Both default to `<role>_activate: true`. Each installs into `~/.local/share/<adapter>/<version>/` beside older versions and points `~/.local/bin/<adapter>` at that version's executable, `~/.local/share/<adapter>/<version>/node_modules/.bin/<adapter>`. Pointing that link back at an older version's `node_modules/.bin/<adapter>` executable (not the version directory) rolls back. |
