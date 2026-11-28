---
description: Run and check Ansible plays against lab hosts from a clean checkout.
status: stable
tags: [ansible, lab, ops]
title: Lab guide
type: How-to
---

# Lab guide

## Apply a play from a clean checkout

Use `tbhbops play` to run an Ansible play from any fresh checkout or worktree without assembling `uv`, `ANSIBLE_CONFIG`, or collection install commands by hand.

```sh
tbhbops play <playbook> --limit <pattern> --inventory-dir <dir>
```

Pass a bare playbook name such as `lab-hosts` to resolve `ops/ansible/playbooks/lab-hosts.yml`, or pass a path directly. Provide the external inventory directory with `--inventory-dir` or by setting `TBHBOPS_INVENTORY_DIR` in your environment. When both exist, `--inventory-dir` wins. That directory must contain `hosts.yml`, and this repository stores no inventory paths.

### Check before applying

Every run defaults to check-and-diff mode (`--check --diff`) and prints the active mode on its first line. Checking first catches host drift and sizing mismatches against the live target before anything changes on disk.

Output streams as Ansible runs. At the end, `tbhbops play` prints a `changed tasks:` block listing each task that reported a change next to its hosts. A clean check ends with `changed tasks: none` and exit status `0`, which shows the target already matches the play.

After the check output shows only expected changes, re-run the same command with `--apply` to drop `--check` while keeping `--diff`:

```sh
tbhbops play <playbook> --limit <pattern> --inventory-dir <dir> --apply
```

### Machine requirement

Run `tbhbops play` from a machine that holds the controller's session key for the target's ops account. Today's run hosts hold no controller key, so an automated run host can't connect to lab targets. The command removes `SSH_AUTH_SOCK` from Ansible's child environment so SSH uses the configured key instead of an inherited agent socket.

### Common first failures

- **Missing or broad `--limit`**: the command requires `--limit` and refuses an empty pattern or `all` with exit status `2`. Name one host or a narrow group.
- **Missing collections**: a fresh checkout has no `ops/ansible/collections` directory. `tbhbops play` checks `ops/ansible/requirements.lock.json` and installs the pinned collections from `ops/ansible/requirements.yml`, or prints one line and skips the install when they're already present. If that install fails, the command exits with the installer's nonzero status and doesn't run the play.
- **Unknown host key**: `ops/ansible/ansible.cfg` keeps SSH host key checking on. If the target's host key isn't in your SSH `known_hosts` file, SSH refuses the connection before any task runs. Add the verified host key first, then retry the check run.
