# `host_pull`

Installs the pull wrapper, a systemd service and an hourly timer. The unit runs the wrapper under `flock`. The wrapper runs `ansible-pull -c local --full --verify-commit` against one ref (`candidate` on the canary, `stable` elsewhere), with `-e @<own vars file>` as the only vars input. The keyring holds only the release signing key, which the `host_pull_signing_key` input supplies.

Each run appends one JSON line to `/var/log/host-pull/host-pull.jsonl`: `run`, `commit`, `ref`, `ok`, `changed`, `failed`, `unreachable`, `reason` (`verify`, `fetch` or `play`) and `duration`. An unsigned commit fails with reason `verify`.

`host_pull_check` is true by default, so the first runs only report drift. The role does not deliver the vars file.
