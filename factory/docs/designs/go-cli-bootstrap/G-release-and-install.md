---
type: Design Appendix
title: Release and install
description: Release verified Go binaries beside the installed Python entry point.
tags: [cli, release, bazel, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Release and install

[Design overview](README.md)

Install and release evidence is at `ec917d3c48cf`.

## Existing install

The uv-installed Python entry uses Python Enhancement Proposal 610 metadata or a wheel stamp. `tbhbdev install` configures hooks and shims. `tbhbdev install cli REVISION` verifies a Python build before switching the entry. See `factory/cli/src/tbhbdev/{version.py,install/cli_build.py,install/command.py}`.

## Produce the Go release

Dispatch the command-line tool workflow on a reviewed main commit and version. It verifies the commit, creates the protected `factory/cli/v0.1.0` tag and stages a draft. The first release includes root help and `--version`. Verify hook dispatch separately with the test-only binary. Publish the command leaves in a later release after issues 12b, 13, 17, and U1b pass. Keep config tags independent and exclude Python-only changes from Go releases. [Tag writers and pin checks](O-tags-and-pins.md)

| OS | Architectures | Assets |
| --- | --- | --- |
| macOS | arm64, amd64 | `tbhbdev-next_darwin_arm64`, `tbhbdev-next_darwin_amd64`, `tbhbdev-next-content_darwin_arm64`, `tbhbdev-next-content_darwin_amd64` |
| Linux | arm64, amd64 | `tbhbdev-next_linux_arm64`, `tbhbdev-next_linux_amd64`, `tbhbdev-next-content_linux_arm64`, `tbhbdev-next-content_linux_amd64` |

The `tbhbdev-next-content` helper runs the command leaves that link the GitHub client, such as `release`. The root binary looks in its own directory for the helper that has its platform suffix, such as `tbhbdev-next-content_linux_amd64` beside `tbhbdev-next_linux_amd64`, and then for the plain name `tbhbdev-next-content`. An install places the helper beside `tbhbdev-next`.

Build the pure Go `go_binary` for all four `rules_go` target platforms from the peeled commit, including its workspace config source. See `factory/agent-capacity/cmd/agent-capacity/BUILD.bazel` and `MODULE.bazel`. Use a release-only workspace status command with stable tag version and full commit keys, `--stamp` and `rules_go` `x_defs`. Set both marked strings with linker `-X` through `x_defs` and strip with `-s`. Build each target twice from the same inputs in independent output bases with the same stable stamp and paths. Compare `go tool buildid` and `SHA-256` for both artifacts and fail a mismatch. Link delimited `TBHB_VERSION=<tag>;` and `TBHB_COMMIT=<sha>;` strings. Parse them for the Factory and require exactly one complete matching pair in the stripped Intel image. Local unstamped builds report `dev` and `unknown`. The binary never runs Git at startup.

Stage all four executables and a `SHA-256` manifest on a draft GitHub Release. Verify each asset's executable format, target architecture, and checksum. Run the asset with `--version --json` on `ubuntu-26.04` (Linux amd64) and `xcode-27` (macOS arm64), as used in `.github/workflows/ci.yml` and `.github/workflows/macos-cache-fill.yml`. Add and prove the `ubuntu-24.04-arm` job before first release for Linux arm64. Require the tag version and full commit on those native runs. For Darwin amd64 inspect the Mach-O CPU and embedded version/commit using a stamp reader tested on the stripped image, and verify the digest. Run the Intel binary under Rosetta when available. Intel native execution is outside the release contract. Publish only a complete release. On retry, reuse a draft for the same commit. A published version is immutable.

## Install alongside Python

Provide an opt-in action in the Python installer `tbhbdev install next VERSION`, reachable from the current top-level installer. Upgrade Python once to get this action and the quota helper.

1. Resolve the explicit command-line release tag. Map the runtime OS and CPU to one asset, including `aarch64` to `arm64` and `x86_64` to `amd64`. Reject an unsupported target before changing the installation.
2. Under an install lock for the Go binary, stage the asset in a temporary directory on the destination filesystem. Verify the release checksum before execution, set executable permissions, then compare `--version --json` with the requested version and peeled tag commit.
3. Keep the verified file in `$HOME/.local/share/tbhbdev/next/builds/COMMIT/tbhbdev-next`. Atomically replace only the `$HOME/.local/bin/tbhbdev-next` link. Keep the previous verified build of the Go binary. Reinstalling an earlier version uses the same procedure and serves as rollback.
4. Verify a repeated install is safe. A failed download, wrong architecture, wrong commit hash or wrong stamp leaves the live entry usable. Neither the hook commands nor the `$HOME/.local/bin/tbhbdev` entry point needs to change.

Before retiring Python, give Go its own install and update path, migrate the callers and then switch the `tbhbdev` entry point.

Smoke-test an install, upgrade and rollback under a temporary home on both operating systems. Capture `tbhbdev --version`, the Python entry's target and hook file digests before and after. Also check `tbhbdev-next --version --json` by its installed name. For the later release, a check with a read-only session credential must complete one `repo view` through the normal installed entry point.

## Bundle the release into agent runs

At `ec917d3c48cf`, Python's `agent/cli_bundle.py` packs the running package, distribution metadata, and dependency pins. `agent/launch/ship.py` sends that tar with the run inputs. `agent/launch/decisions/bootstrap.py` checks the archive, creates `NAME.cli/{lib,bin,venv}` and passes `--cli-sha256` and `--scan-sha256` to the bundled entry. `agent/bundle/run.py` repacks the extracted library for its check. The dispatcher writes `NAME.build` under the run lock. `agent/bundle/stamp.py` records the first use of each Python tool kind in the run log. Paths here are relative to `factory/cli/src/tbhbdev`.

1. After Python `agent launch` selects the run host, probe its OS and CPU there (`uname -s`, `uname -m`). Normalize Darwin/Linux and arm64/aarch64 or amd64/x86_64 using the installer's four-asset table. Pin the later release’s tag, peeled commit and manifest `SHA-256` in Python. A reviewed release bump updates all three. Verify the manifest before using its asset hashes, including cached bytes. An unknown target or missing manifest entry fails launch.
2. Extend `ship.send` with a separate Go executable in the run transfer. Carry its expected `SHA-256` from the release manifest through receive and start with the proposed `--next-sha256` option. Carry version, commit, and asset name in launch metadata. Keep the Python tar and scan digests separate. Under the run-name claim, verify a regular, with no symbolic link file against the expected Go digest before making it executable at `NAME.cli/bin/tbhbdev-next`. Refuse incomplete inputs and clean up through the existing owner-scoped recovery path.
3. At start, recheck the staged executable, including after a retry. Consume the mandatory digest option in `agent/bundle/run.py` before dispatch. Run that exact file with `--version --json` and compare its build with the release metadata before starting the harness. Missing bytes, mismatched digest, wrong platform, or wrong stamp fail launch. `agent/bundle/home.py` and `agent/run_host/preflight.py` put the bundle bin directory on the run's tool and harness search paths. Keep it ahead of account installs in both, including the Codex shell PATH override.
4. Extend `NAME.build` with a Go entry containing release tag, full commit, platform, verified `SHA-256` and run-relative executable. The Go entry point records its linked version/commit, executable and command kind on use with the existing run log and stamp directory. Use a Go-specific marker per kind and build, claimed alone, so Python and Go stamps coexist. Each call uses the pinned run executable. Repeated calls of one kind share its build line. Keep the build record and log after bundle cleanup.

Install the later release through the existing installer. For rollout acceptance, launch through Python on each agent host, put a distinguishable older binary later on PATH, and run the bundled tool by name inside the harness. Match its resolved path, version, commit, build record and first-use log against the published manifest. Repeat the call and check stamp deduplication. Exercise both profiles, a different driver/host architecture, tampering after transfer, and a missing Go asset. A missing binary must fail even with a working host install. [Final Epic issue](H-bootstrap-delivery.md)
