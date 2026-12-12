# `host_pull`

<!-- cspell:words lockf -->

This role schedules a pull every hour. Linux uses a systemd timer and `flock`. macOS uses the `dev.tbhb.host-pull` LaunchDaemon and `lockf`. The settings refresh in `agent_reconverge` has its own 900-second schedule.

Each run pulls one ref with `ansible-pull -c local --full --verify-commit`: `candidate` on the canary, `stable` elsewhere. Vars come from `-e @<own vars file>` and nothing else. The keyring contains the release signing key from `host_pull_signing_key` and no other key.

A run appends one JSON line to `/var/log/host-pull/host-pull.jsonl` with these fields: `run`, `commit`, `ref`, `check`, `ok`, `changed`, `failed`, `unreachable`, `reason` (`verify`, `fetch` or `play`), `duration`, `drift` (`true` when `changed` is over 0 on the same commit as the previous run), and `changes`. The `changes` array lists queued Change IDs that this host has completed, and is empty on check-mode and failed runs. An unsigned commit fails with reason `verify`.

`host_pull_check` defaults to true, so first runs report drift and leave the host unchanged. A render step delivers the vars file. This role doesn't write it.

## Linux bootstrap

Run `playbooks/host-pull-linux.yml` with the controller inventory and limit it to the hosts to enroll. Provide the release public key and the path to each host's rendered vars. Set `host_pull_ref: candidate` for the Linux canary and use the default `stable` for the other hosts. Switch `host_pull_check` to false after checking the drift report.

The operations account needs sudo for bootstrap and working Git, GnuPG, and `flock`. On Ubuntu, provide `ansible-pull` on the system service's path and the existing agent and harness variables in the host's vars file. On storage hosts, bootstrap builds an isolated Ansible environment on the interpreter installed by `nas_python`. The timer uses that interpreter for the Git checkout and the local play.

The Linux entry play gathers facts on storage. On Ubuntu it converges the agent account, its settings schedule, and the harness. Shared services stay on the controller.

## macOS bootstrap

Provision the agent workspace and signing tools before running `playbooks/host-pull-macos.yml` as `ops`. Bootstrap needs the release public key and the path to the Mac's own rendered vars. The Mac needs passwordless sudo for `ops` and working `git`, `gpg`, and `ansible-pull` binaries on the daemon's path. The single-host inventory uses the Mac's short hostname to match `ansible-pull`'s host limit.

## Canary verification

1. Bootstrap the canary with `host_pull_ref: macos/candidate` in check mode.
2. When the drift report is clean, set `host_pull_check: false` and confirm two successful apply runs at the same commit with `changed: 0` on the second.
3. Try a bad signature in an isolated checkout. The wrapper must exit with `reason: verify` before applying roles.
4. After promotion, bootstrap the remaining Macs with the default `macos/stable` ref.
