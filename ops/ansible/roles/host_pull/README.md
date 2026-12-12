# `host_pull`

This role installs a pull wrapper with an hourly schedule. Linux uses a systemd timer and `flock`. macOS uses the `dev.tbhb.host-pull` LaunchDaemon and `lockf`. The settings refresh in `agent_reconverge` has its own 900-second schedule.

Each run pulls one ref with `ansible-pull -c local --full --verify-commit`: `candidate` on the canary, `stable` elsewhere. Vars come from `-e @<own vars file>` and nothing else. The keyring contains the release signing key from `host_pull_signing_key` and no other key.

A run appends one JSON line to `/var/log/host-pull/host-pull.jsonl` with these fields: `run`, `commit`, `ref`, `check`, `ok`, `changed`, `failed`, `unreachable`, `reason` (`verify`, `fetch` or `play`), and `duration`. An unsigned commit fails with reason `verify`.

`host_pull_check` defaults to true, so first runs report drift and leave the host unchanged. A render step delivers the vars file. This role doesn't write it.

## macOS rollout

Run `playbooks/host-pull-macos.yml` as `ops` with the canary selected first. The Mac needs passwordless sudo for `ops`, `git`, `gpg`, and a working `ansible-pull` on the daemon's path. The agent's workspace and signing tools must already be provisioned for `agent_harness`. Supply the release public key and the path to the Mac's own rendered vars. The daemon uses the Mac's short hostname for the single-host inventory so it matches the host limit that `ansible-pull` imposes.

Set `host_pull_ref: macos/candidate` on the canary. Preview there first, then set `host_pull_check: false` and look for two successful apply runs at the same commit with `changed: 0` on the second. Test signature rejection on an isolated checkout and confirm the wrapper exits with `reason: verify` before applying roles. After promotion, bootstrap the remaining Macs with the default `macos/stable` ref. The signed entry playbook applies the agent account and harness roles locally and requires the `ops` invoker.
