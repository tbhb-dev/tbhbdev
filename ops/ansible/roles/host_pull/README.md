# `host_pull`

This role installs a pull wrapper and systemd units that run it every hour. A `flock` call wraps each run.

Run `playbooks/host-pull.yml` from the controller to install the timer. It defaults to `stable`. Set `host_pull_ref: candidate` on the canary when bootstrapping it. The storage host's inventory selects the managed `ansible_python_interpreter` and connects as the pull account. The play installs Ansible Core on that Python before it installs the timer. Ubuntu hosts use their existing `ansible-pull` and need the pinned `ansible.posix` collection available to the pull account.

Each run pulls a signed ref with `ansible-pull -c local --full --verify-commit`. Vars come from `-e @<own vars file>`. The keyring contains the release signing key from `host_pull_signing_key`. On Ubuntu the pulled play configures the agent account and harness. On storage hosts it gathers facts using the managed Python.

A run appends one JSON line to `/var/log/host-pull/host-pull.jsonl` with these fields: `run`, `commit`, `ref`, `check`, `ok`, `changed`, `failed`, `unreachable`, `reason` (`verify`, `fetch` or `play`), `duration`, and `drift` (`true` when `changed` is over 0 on the same commit as the previous run). An unsigned commit fails with reason `verify`.

`host_pull_check` defaults to true, so first runs report drift and leave the host unchanged. A render step delivers the vars file. This role doesn't write it.
