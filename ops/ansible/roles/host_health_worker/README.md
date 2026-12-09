---
type: Readme
title: The host-health worker role
description: Run the host-health worker and enroll its client leaf.
tags: [ansible, host-health, certificates]
status: draft
---

The `host_health_worker` role runs the host-health worker under its own account. It builds the binary on the controller and installs a systemd unit on Linux or a LaunchDaemon on macOS.

## Enrollment

Turn enrollment on by setting all five `host_health_worker_enroll_*` settings. Leave them empty to keep it off.
On a second apply, the role keeps the key and the leaf while `host-health certificate status` prints `valid`.
A different word starts an enrollment.

1. On the controller, `step ca token` runs for the host's one URI. The token is good for one use.
2. Next, the role writes the token to `enroll.token` in the state folder, mode 0600, and runs `host-health enroll -token-file` on it.
3. Last, it deletes the token file after a success and after a failure, then restarts the worker.

Tasks that handle the token set `no_log`, which keeps the token out of logs and task output.
Once enrolled, `client.crt` should hold the leaf and then the intermediate, in the order the renew endpoint returns them.

## Not yet verified

Nobody has read the signing authority's settings or run a test enrollment, so this section states no value.
Before the role goes to a host, record here the token lifetime, the renewal setting and the field names of the sign response, each with the command that read it.
Stop if the provisioner turns renewal off. The worker renews its leaf at two-thirds of its lifetime.

The worker has no `host-health enroll` command yet, and the role has no Molecule scenario with a fake CA.
