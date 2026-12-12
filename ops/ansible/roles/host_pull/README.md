# `host_pull`

This role installs a pull wrapper, a systemd service, and an hourly timer. A `flock` call wraps each run.

Each run pulls one ref with `ansible-pull -c local --full --verify-commit`: `candidate` on the canary, `stable` elsewhere. Vars come from `-e @<own vars file>` and nothing else. The keyring contains the release signing key from `host_pull_signing_key` and no other key.

A run appends one JSON line to `/var/log/host-pull/host-pull.jsonl` with these fields: `run`, `commit`, `ref`, `check`, `ok`, `changed`, `failed`, `unreachable`, `reason` (`verify`, `fetch` or `play`), `duration`, and `drift` (`true` when `changed` is over 0 on the same commit as the previous run). An unsigned commit fails with reason `verify`.

`host_pull_check` defaults to true, so first runs report drift and leave the host unchanged. A render step delivers the vars file. This role doesn't write it.
