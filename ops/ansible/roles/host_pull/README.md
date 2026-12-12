# `host_pull`

This role installs a pull wrapper, a systemd service, and an hourly timer. A `flock` call wraps each run.

Each run pulls one ref with `ansible-pull -c local --full --verify-commit`: `candidate` on the canary, `stable` elsewhere. Vars come from `-e @<own vars file>` and nothing else. The keyring contains the release signing key from `host_pull_signing_key` and no other key.

A run appends one JSON line to `/var/log/host-pull/host-pull.jsonl` with these fields: `run`, `commit`, `ref`, `check`, `ok`, `changed`, `failed`, `unreachable`, `reason` (`verify`, `fetch` or `play`), `duration`, and `drift` (`true` when `changed` is over 0 on the same commit as the previous run). An unsigned commit fails with reason `verify`.

`host_pull_check` defaults to true, so first runs report drift and leave the host unchanged. A render step delivers the vars file. This role doesn't write it.

## Bootstrap

Run [the bootstrap playbook](../../playbooks/bootstrap-linux-pull.yml) from the controller after delivering the host's vars file and release signing key. Set `host_pull_ref: candidate` in the canary's inventory. The role defaults to `stable`.

Linux agent and service VMs need Ansible and the pinned collections from [requirements.yml](../../requirements.yml) installed for the pull account. In the Ansible directory, run `ansible-galaxy collection install -r requirements.yml -p ~/.ansible/collections`. The agent workspace and signing prerequisites also need to be in place for [the harness role](../agent_harness/README.md).

For storage hosts the bootstrap runs as `ops` and installs the pull client on the managed Python before setting up the timer. Set `ansible_python_interpreter` to the managed interpreter in both the controller inventory and the host's vars file.
