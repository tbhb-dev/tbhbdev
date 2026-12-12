# `host_pull`

This role installs a pull wrapper, a systemd service, and an hourly timer. The unit runs the wrapper under `flock`.

The wrapper runs `ansible-pull -c local --full --verify-commit` against one ref: `candidate` on the canary, `stable` elsewhere. Its one vars input is `-e @<own vars file>`. The release signing key from `host_pull_signing_key` is the single key in the keyring.

Each run appends one JSON line to `/var/log/host-pull/host-pull.jsonl`. The fields are `run`, `commit`, `ref`, `ok`, `changed`, `failed`, `unreachable`, `reason` (`verify`, `fetch` or `play`), and `duration`. An unsigned commit fails with reason `verify`.

`host_pull_check` defaults to true. First runs report drift and change nothing. A render step delivers the vars file; the role doesn't write it.
