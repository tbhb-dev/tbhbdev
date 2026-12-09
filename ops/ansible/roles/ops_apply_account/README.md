---
type: Readme
title: The apply account role
description: The ops_apply_account role gives the controller's apply account its session keys and play PATH, and clones the repositories with pushes off.
tags: [ansible, ops, ssh, apply]
status: draft
---

`ops_apply_account` sets up the Linux account whose sessions run the controller's plays. The account must exist already, and git must be installed. `playbooks/ops-apply-account.yml` applies the role to the `lab` hosts.

## What it does

- Adds each key in `ops_apply_account_session_keys` to the account's `authorized_keys`. Keys already there stay.
- Writes `~/.ssh/environment` with `PATH` set to `ops_apply_account_path`. sshd reads that file only when `PermitUserEnvironment` allows it. The role doesn't change sshd.
- Clones each entry of `ops_apply_account_repos` as the account and sets `remote.origin.pushurl` to `no_push` in the clone. A clone that exists is never updated, so a converged host reports no change.

The role holds no key and no repository. The caller supplies both lists. Options are in `meta/argument_specs.yml`.

## Check run

`playbooks/ops-apply-account.yml --check` on a converged host ends with `changed tasks: none` when run through `tbhbops play`. The Molecule scenario runs the converge playbook in check mode after converging and requires `changed=0`.
