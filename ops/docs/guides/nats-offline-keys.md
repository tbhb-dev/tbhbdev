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

- Work on an offline machine with `nsc` and the 1Password command-line tool. Never write a seed to a file that stays after the session ends.
- Keep `nsc` state in a temporary directory on a memory-backed filesystem. Point the `nsc` key and home variables at it, and remove it at the end.
- Operator seeds and operator-use credentials go in the operator vault. The apply path's own token must not read that vault.
- The vault and item names come from the authentication appendix of the cluster design, so this guide doesn't repeat them.

## Create the keys

```sh
export NSC_HOME="$(mktemp -d /dev/shm/nsc.XXXXXX)"
export NKEYS_PATH="$NSC_HOME/keys"
nsc add operator NATS
nsc add account SYS
nsc edit operator --system-account SYS
nsc add account OPS
```

Add the three users, one to `SYS` and two to `OPS`, with the limits and permissions that the appendix lists. Then check each one:

```sh
nsc describe operator
nsc describe account SYS
nsc describe account OPS
nsc describe user --account <account> --name <user>
```

Generate the route secret and the backup keys the same way, without leaving them on disk:

```sh
openssl rand -base64 32
```

## Store the items

Create each item with `op item create`, and pass the value on standard input or as a template, never as a command-line argument that shows in the process list. Store each seed and credential in the item the appendix names for it.

## Grant and verify

1. Grant Connect read access to the vaults that the apply path reads, and no others. A reviewer approves this grant.
2. Run a dry run of the apply path and confirm it reads every reference through Connect.
3. With the apply path's own token, read an item in the operator vault. The read must fail.

## Clean up

```sh
rm -rf "$NSC_HOME"
unset NSC_HOME NKEYS_PATH
```
