---
type: Readme
title: The host-health worker role
description: Run the host-health worker and enroll its client leaf.
tags: [ansible, host-health, certificates]
status: draft
---

The `host_health_worker` role runs the host-health worker under its own account. The role installs a systemd unit on Linux or a LaunchDaemon on macOS, and it takes the released binary by version and checksum instead of compiling one.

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
- It runs as 65532:65532 with all capabilities dropped and a read-only root, so both account IDs must be 65532.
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
