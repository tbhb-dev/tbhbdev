---
description: Create the NATS operator, accounts, users, and backup keys offline and store each in its vault item.
status: draft
tags: [nats, nsc, 1password, ops]
title: NATS offline key creation
type: How-to
---

# NATS offline key creation

This guide creates the `NATS` operator, the `SYS` and `OPS` accounts, their three users, the route secret, and the backup keys. Run it once, before the first apply of the cluster. No server uses these items until then, so deleting them undoes the change.

## Rules

- Work on one machine with `nsc` and the 1Password command-line tool. Keep it offline while you generate keys. Never write a seed to a file that stays after the session ends.
- Work in two phases on that machine: generation offline, then storage online. Don't reboot, sleep to disk, or log out between the phases, because the memory-backed directory must survive.
- Keep `nsc` state in a temporary directory on a memory-backed filesystem. Point the `nsc` key and home variables at it, and remove it at the end.
- Operator seeds and operator-use credentials go in the operator vault. The apply path's own token must not read that vault.
- The vault and item names come from the authentication appendix of the cluster design, so this guide doesn't repeat them.

## Create the keys

Disconnect the machine from the network first. Turn off every network interface, including tunnel interfaces.

```sh
export NSC_HOME="$(mktemp -d /dev/shm/nsc.XXXXXX)"
export NKEYS_PATH="$NSC_HOME/keys"
nsc add operator NATS
nsc add account SYS
nsc edit operator --system-account SYS
nsc add account OPS
```

Add one user to `SYS` and two to `OPS`. Give each the limits and permissions that the appendix lists. Then check each one:

```sh
nsc describe operator
nsc describe account SYS
nsc describe account OPS
nsc describe user --account <account> --name <user>
```

Generate the route secret and the backup keys the same way, and write each to a file in `$NSC_HOME`, never elsewhere:

```sh
openssl rand -base64 32
```

Keep the temporary directory in place and go to the storage phase.

## Store the items

1. Reconnect the same machine to the network and run `op signin`.
2. Create each item with `op item create`. Pass the value on standard input or as a template from `$NSC_HOME`, never as a command-line argument that shows in the process list. Store each seed and credential in the item the appendix names for it.
3. Read each item back with `op item get` to confirm that it stored.

## Create the smoke credentials

The smoke play runs headless with the apply path's own token, which can't read the operator vault. Don't point it at an operator credential. Create two dedicated users in `OPS` with the smallest limits that the smoke play needs: one for the messages and one for the backup. Store each credential file in an item in a vault that the apply path reads, as the cluster design's authentication appendix directs. Then set `nats_smoke_user_ref` and `nats_smoke_backup_ref` in the inventory to those items.

## Grant and verify

1. Grant Connect read access to the vaults that the apply path reads, and no others. A reviewer approves this grant.
2. Run a dry run of the apply path and confirm it reads every reference through Connect.
3. With the apply path's own token, read an item in the operator vault. The read must fail.
4. With the same token, read both smoke credential items. Both reads must succeed.

## Clean up

Do this after you store every item and read it back.

```sh
rm -rf "$NSC_HOME"
unset NSC_HOME NKEYS_PATH
op signout
```
