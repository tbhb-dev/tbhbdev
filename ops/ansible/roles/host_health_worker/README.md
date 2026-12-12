---
type: Readme
title: The host-health worker role
description: Run the host-health worker and enroll its client leaf.
tags: [ansible, host-health, certificates]
status: draft
---

<!-- cspell:words synology syno synogroup synouser memberadd -->

The `host_health_worker` role runs the host-health worker under its own account. The role installs a systemd unit on Linux or a LaunchDaemon on macOS, and it takes the released binary by version and checksum instead of compiling one. A `Synology` `DSM` host takes the path in the next section.

## `Synology` `DSM`

A `Synology` `DSM` host has no `groupadd` or `useradd`. The role treats a host as `DSM` when `host_health_worker_dsm` is true, which defaults to true for a host in the `nas` group, the group that the `dsm_accounts` role runs on. Set the variable in the inventory for a `DSM` host outside that group. Other hosts keep the path in the preceding sections.

- The role reads `/etc/passwd` and `/etc/group` first, and creates only the group and user that are absent. `synogroup --add` makes the group and `synouser --add` makes the user, with a random password that nobody keeps and the expired flag set, so the account can't log in. Then `synogroup --get` shows whether the user is in its group, and `synogroup --memberadd` adds it when it isn't. A second apply changes nothing on the host. Check mode lists each step that a real run takes.
- `synogroup` and `synouser` live in `/usr/syno/sbin`, which is root-only and off the ops login PATH. The group, user, read and membership calls use the full path from `host_health_worker_dsm_tools` and run with `become`.
- `synogroup` and `synouser` take no ID, so `DSM` picks them, and `host_health_uid` and `host_health_gid` need only a positive value there. The role reads the IDs back and uses them for the state folder, the token file, and the container's `user`, so a container on `DSM` doesn't need 65532.
- The `systemd_service` module doesn't drive `DSM` systemd. The role runs `/usr/bin/systemctl` as the `registry` role does. It reloads, then enables and starts the unit when `is-enabled` and `is-active` report that it isn't, and the restart handler runs `systemctl restart`.
- Every `docker` task runs with the PATH `/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin`, which the `registry` role uses too, because the default PATH on `DSM` misses `docker`. The tasks are the Compose probe, the Compose project, and the one-shot containers.

Nobody has run this against a `DSM` host, and no Molecule scenario covers it, because the scenario image is plain Ubuntu without `synogroup` or `synouser`. The pytest suite checks the task files and the templates, and the first apply on a `DSM` host is the real test.

## Release binary

Set `host_health_worker_version`, `host_health_worker_release_url` and `host_health_worker_sha256`, a map of platform to checksum.
The controller downloads the binary into `~/.cache/host-health-worker/<version>/<platform>`. The play compiles nothing.
`get_url` checks the checksum before it keeps the file, and that check runs before the first task that changes a host. A wrong checksum stops the play with the hosts untouched.

## Inventory

The host-health playbooks target the group `host_health`.
Each host in it sets the required `host_health_uid`, `host_health_gid`, `host_health_host`, `host_health_worker_address` and `host_health_worker_tls_ca`. The file `meta/argument_specs.yml` lists every other setting.
The playbooks read only those settings.

## Container mode

On a storage host, set `host_health_worker_container: true` and `host_health_worker_image` to run the worker as the Compose project `host-health`, and the role doesn't install a unit or a LaunchDaemon.
The role passes `community.docker.docker_compose_v2` an inline definition, and every setting is a flag in its `command`.
The role stops with `host_health_worker: docker compose is missing` when `docker compose version` fails.

- The container joins one bridge network of its own, and `host_health_worker_extra_hosts` maps the names that the bridge doesn't resolve.
- Its entrypoint is the mounted binary. The binary is read-only, and so is each disk in `host_health_worker_disks`. The worker gets each disk as `--disk-mount` only when `host_health_worker_disk_mount_flag` is true. Set it only with a release whose worker registers that flag, because an older worker exits at argument parsing. The state folder is read-write. The CA file is a read-only mount, and exists only when you set a CA. Without a CA the worker runs over plaintext.
- It runs as the account's IDs with all capabilities dropped and a read-only root. Off `DSM` both account IDs must be 65532, and on `DSM` it runs as the IDs that `DSM` picked.
- `enroll` and `certificate status` run as `docker compose run` one-shot containers from the same definition. The roots have to be files inside the state folder, because no other mount holds them.

Before a first run, check that a container on a bridge network can call the private services by name.

## Enrollment

Turn enrollment on by setting all five `host_health_worker_enroll_*` settings. Leave them empty to keep it off.
On a second apply, the role keeps the key and the leaf while `host-health certificate status` prints `valid`.
A different word starts an enrollment.

1. On the controller, `step ca token` runs for the host's one URI. The token is good for one use.
2. Next, the role writes the token to `enroll.token` in the state folder, mode 0600, and runs `host-health enroll --token-file` on it.
3. Last, it deletes the token file after a success and after a failure, then restarts the worker.

Tasks that handle the token set `no_log`, which keeps the token out of logs and task output.
Once enrolled, `client.crt` should hold the leaf and then the intermediate, in the order the renew endpoint returns them.

## Not yet verified

Nobody has read the signing authority's settings or run a test enrollment, so this section states no value.
Before the role goes to a host, record here the token lifetime, the renewal setting and the field names of the sign response, each with the command that read it.
Stop if the provisioner turns renewal off. The worker renews its leaf at two-thirds of its lifetime.

The worker has no `host-health enroll` command yet, and the role has no Molecule scenario with a fake CA.
