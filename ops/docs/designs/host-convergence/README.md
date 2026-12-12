---
type: Design Draft
title: Continuous host convergence
description: Hosts converge and apply one-time Changes with ansible-pull, then send their results to Loki.
tags: [ansible, convergence, loki, design]
status: draft
owner: ops
updated: "2026-12-12"
decisions_open: 0
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Continuous host convergence

| Status | Owner | Updated | Needs from tbhb |
| --- | --- | --- | --- |
| Draft | ops | 2026-12-12 | Nothing |

## Summary

Before host pulls, operators ran plays by hand or through the apply controller for each Change. Between plays, hosts drifted. The separate `agent_reconverge` schedule refreshes one account's settings every 15 minutes.

Each host converges itself on a timer. The timer starts `ansible-pull`, which applies the roles and writes one result line. Alloy sends that line to Loki. A Grafana alert watches for drift, failed runs, and missing runs. One canary host per class runs a new ref first.

The operator decided to build convergence first, with `ansible-pull` started by each host's own timer. Deploys stay on the deploy agent, which pulls a signed lock every 30 seconds. After convergence has run for a while, ops judges whether deploys move to `ansible-pull`.

## Options weighed

| Option | Gain | Cost |
| --- | --- | --- |
| Scheduled controller run | The controller keeps the inventory and the logs in one place. Hosts run nothing new. | Every host depends on one controller and on SSH. One broken trust file locks out all hosts at once. The run time grows with the host count. |
| Drift reports without applying | Hosts remain unchanged, which makes it a safe start. | A report corrects nothing. Each row waits for a person to run a play, and that manual step is what this work removes. |
| `ansible-pull` | Each host fetches and applies its own roles with no inbound SSH. A dead controller doesn't stop any host, and a host that was offline catches up on its next run. | Each host keeps a clone and runs code as root. A bad commit can spread to the hosts that pull it. Results wait on the host until Alloy sends them. |

The design picks `ansible-pull`. It removes most SSH use, which the plan sets as the target, and it fits the later move to Temporal-run agent launches. The canary, the signed ref, and the limited role set (all below) bound its main risk. Drift reports come with it. A run on a converged host leaves it unchanged, so any change in a run is drift.

## The run

The `host_pull` role installs a systemd timer on Linux and a LaunchDaemon on macOS. Both run once an hour. The Linux timer adds a random delay of up to five minutes. Each run follows these steps.

1. It fetches the ref with `ansible-pull`. The run omits `--only-if-changed`, so an unchanged commit still runs and the run undoes a hand edit on the host.
1. It checks the signature of the commit with `--verify-commit`. An unsigned or unknown commit ends the run with a failure result.
1. It runs the class's local entry playbook. The playbook converges the scheduled roles and then applies any unfinished Changes targeting this host.
1. It writes one JSON line with the ref, commit, check mode, success, task counts, failure reason, duration, drift, and completed Change IDs. Alloy attaches the host name.

A lock file stops overlapping runs. The Linux service stops a run after 50 minutes.

## Private inputs for the local plays

Each entry play targets the local host. Bootstrap delivers a rendered vars file for that host outside the public clone. The pull wrapper passes the file to Ansible with a single-host inventory. The file supplies role options and any host-specific Change targets. Deliver updates to that file before a Change depends on them.

## Signer trust for root

The pull service sets its own `GNUPGHOME`. Bootstrap imports the release public key into that keyring. `ansible-pull --verify-commit` verifies the signed candidate or stable commit before running any task. The local plays use `become` for privileged tasks.

## Which ref a host pulls

The convergence workflow advances signed candidate refs from `main`. The canary pulls the candidate ref. Promotion moves the stable ref to the tested commit after two clean apply runs on that commit, with zero changes on the second. Other hosts in the class pick up the commit on their next stable pull. A failed canary run holds promotion.

## Classes and canaries

The operator chose one canary per class. The deployment-specifics document, kept outside this repository, gives each host name.

| Class | Canary ref | Other hosts |
| --- | --- | --- |
| Linux | `candidate` | `stable` |
| macOS | `macos/candidate` | `macos/stable` |

The Linux bootstrap includes network-attached storage. Windows still needs a pull path if it relies on the controller.

## Apply changes once

Queue each Change in `host_changes_queue` in the `host_changes` role's `vars/main.yml` with an `id` and a `targets` list. Use a unique ID made of lowercase letters, digits, and hyphens. Start it with a letter or digit. Put its local Ansible tasks in `tasks/changes/<id>.yml`. A host matches when one of its targets is in the entry's list. Hosts default to the `linux` or `macos` target. A host's rendered vars can set `host_changes_targets` to its full set of targets for a narrower rollout.

The canary runs a matching Change on its first pull of a signed candidate containing the Change, with check mode off. The rest of the class runs it under the same conditions after promotion to stable, even if it missed earlier pulls. The play records a completion marker on that host after the tasks and their handlers succeed. A failed run can leave some tasks done. Write tasks that tolerate a retry and support check mode. Keep the entry and task file queued until every intended host has proof. Use a new ID for a later Change.

### Change proof

Reinstall the `host_pull` wrapper on enrolled hosts before switching proof. Run `playbooks/change-proof.yml` with `change_proof_id`, `change_proof_hosts` (the intended hosts' Loki host names), and `change_proof_since` (the merge timestamp in `RFC 3339` format). The play reads the `host-pull` stream from Loki and passes once each target has a successful apply result for the ID. Record the timestamp, ref, and commit from the proof output on the Change. A preview, failed run, or missing result leaves proof pending.

```bash
mise run playbook -- playbooks/change-proof.yml --check -e @change-proof-vars.yml
```

### Controller timer cutover

Deployment automation outside this checkout runs the watcher and controls the timer. During rollout the watcher waits for Loki proof for queued pull Changes and dispatches controller Changes for hosts still on that path. It uses the deployment inventory to confirm that every class served by the controller has switched to pull and that its hosts have successful results in Loki with `check=false`. At cutover the watcher stops and disables the controller timer. Check that systemd reports `inactive` and `disabled`. The next watcher cycle should have no log line about the timer.

## Failure scope per class

The scheduled convergence role set holds the roles for the agent account, its settings schedule, and the agent command-line tools. A one-time Change can extend that work with reviewed local tasks for its targets.

A bad run on a Linux host can break:

- SSH trust (`authorized_keys` and `known_hosts`), which locks operators out.
- The agent account's groups, shell, or linger setting, which makes agent launches fail.
- The user timers and the pull timer itself, which stops convergence on that host.
- Alloy, which silences telemetry and the alert for that host.
- A tool pin, which stops the agent command-line tool from starting.

The scheduled set leaves out boot, disks, the Grand Unified boot loader menu, the virtual-machine bridge, Docker Engine, and the data services. Review each one-time Change for the effects of its own tasks.

On macOS, a bad run can break:

- The root-owned LaunchDaemons and the pinned Python tree, which stops the daemon.
- The agent account, which loses its setup.
- SSH trust, which locks operators out.

The scheduled set has no disk, FileVault, or network role. The LaunchDaemon runs as the operations account, which needs passwordless sudo for privileged tasks.

On both classes the canary meets a fault first. A bad commit that passes the canary can spread to the class. Recover through an operator's SSH access. Each class keeps one working operator key path during rollout. A role that edits SSH trust must keep the access that the pull run itself needs.

## Drift and run results in Loki

Every run appends a result to `/var/log/host-pull/host-pull.jsonl`. Alloy sends each line to Loki as `service_name="host-pull"` and attaches the host name. Enrollment needs that log source wherever Change proof uses it.

The wrapper reports drift when a run changes tasks on the same commit as the previous run. The log includes the task count for investigation.

## Alerts

The `host-pull` Grafana rule group alerts on drift, failed runs, and hosts that reported within seven days and then stopped sending results for three hours.

## Rollout order

1. Run the entry playbooks on the canaries with `--check --diff`. Read the results in Loki.
1. Apply on the canaries and watch them for one week.
1. Turn on the rest of each class, one host at a time.
1. Switch Change proof to Loki and retire the controller timer when all classes pull.
1. Decide whether deploys join.

## Undo

To halt pulls, stop the affected timer or LaunchDaemon. The existing `agent_reconverge` schedule stays in place. To return Changes to the controller, restore its watcher dispatch and scheduled timer after stopping the host pulls.

## Verification

Merge a test Change to `main` and advance the candidate ref. After the canary's next pull outside check mode, check the expected state and read its Change proof in Loki. After the controller timer cutover, check the timer state and the watcher's next cycle.
