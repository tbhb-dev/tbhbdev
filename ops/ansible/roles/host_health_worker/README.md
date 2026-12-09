---
type: Readme
title: The host-health worker role
description: Run the host-health worker and enroll its client leaf.
tags: [ansible, host-health, certificates]
status: draft
---

The `host_health_worker` role builds the worker on the controller, creates its account and private state folder, and installs a systemd unit on Linux or a LaunchDaemon on macOS.

## Enrollment

Set all five `host_health_worker_enroll_*` settings to turn enrollment on. Leave them empty to turn it off.
The role runs `host-health certificate status` and does nothing when it prints `valid`, so a second apply keeps the key and the leaf.
Any other word starts an enrollment:

1. The controller runs `step ca token` for the host's one URI. The token is one-time.
2. The role writes it to `enroll.token` in the state folder, mode 0600, and runs `host-health enroll -token-file` on it.
3. The role deletes the token file whether or not the enrollment succeeded, then restarts the worker.

Every task that touches the token sets `no_log`, so the token appears in neither logs nor task output.
The enrolled `client.crt` is expected to hold the leaf and then the intermediate, as the renew endpoint returns them.

## Not yet verified

Nobody has yet read the signing authority's settings or run a test enrollment, so this section states no value.
Before the role goes to a host, record here the token lifetime, the renewal setting and the field names of the sign response, each with the command that read it.
Do not enroll if the provisioner forbids renewal: the worker renews its leaf at two-thirds of its lifetime.

The `host-health enroll` command that the role calls does not exist in the worker yet, and the role has no Molecule scenario with a fake CA.
