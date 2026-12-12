---
type: Design Draft
title: Continuous host convergence
description: Each host runs ansible-pull on a timer and sends drift and run results to Loki, where an alert watches them.
tags: [ansible, convergence, loki, design]
status: draft
owner: ops
updated: "2026-12-11"
decisions_open: 0
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Continuous host convergence

| Status | Owner | Updated | Needs from tbhb |
| --- | --- | --- | --- |
| Draft | ops | 2026-12-11 | Nothing |

## Summary

Controller or SSH failures can leave a Change in Needs info. Today the controller uses SSH to run each Change, even when the target host could apply it locally.

On a schedule, each host starts `ansible-pull` to apply its roles and log the result. Alloy sends that line to Loki. Grafana alerts on drift, failure, and silence. One canary per class runs a new ref first.

The operator decided to build convergence first, with `ansible-pull` started by each host's own timer. Deploys stay on the deploy agent, which pulls a signed lock every 30 seconds. After convergence has run for a while, ops judges whether deploys move to `ansible-pull`.

## Options weighed

| Option | Gain | Cost |
| --- | --- | --- |
| Scheduled controller run | The controller keeps the inventory and the logs in one place. Hosts run nothing new. | Every host depends on one controller and on SSH. One broken trust file locks out all hosts at once. The run time grows with the host count. |
| Drift reports without applying | Hosts remain unchanged, which makes it a safe start. | A report corrects nothing. Each row waits for a person to run a play, and that manual step is what this work removes. |
| `ansible-pull` | Each host fetches and applies its own roles with no inbound SSH. A dead controller doesn't stop any host, and a host that was offline catches up on its next run. | Each host keeps a clone and runs code as root. A bad commit can spread to the hosts that pull it. Results wait on the host until Alloy sends them. |

The design picks `ansible-pull`. It removes most SSH use and fits the later move to Temporal-run agent launches. The canary, signed ref, and limited set of recurring roles bound its main risk.

## The run

On Linux a systemd timer starts the run every hour with a random delay of up to five minutes. On macOS a LaunchDaemon starts it every hour. The `host_pull` role installs the schedule alongside the separate 15-minute `agent_reconverge` schedule. Each run does four things in order:

1. It fetches the ref with `ansible-pull`. The run omits `--only-if-changed`, so an unchanged commit still runs and the run undoes a hand edit on the host.
1. It checks the signature of the commit with `--verify-commit`. An unsigned or unknown commit ends the run with a failure result.
1. It runs `playbooks/pull-linux.yml` or `playbooks/pull-macos.yml` locally. The entry play converges its roles and then applies eligible Changes.
1. It writes a JSON line to the result log with the ref, commit, check mode, result, task counts, completed Change IDs, and duration.

A lock file stops overlapping runs. On Linux, systemd limits the service to 50 minutes.

## Private inputs for the local plays

`ansible-pull` uses a single-host inventory named for the local host. Before enabling the timer, render that host's vars to its own file outside the checkout. The wrapper loads the file with `-e` and the local tasks read values from it. Refresh the file when inventory changes. An omitted `host_pull_changes_groups` field selects no Changes.

## Commit signature verification

The service runs as the operations account. Its local play escalates privileges. During bootstrap, the role imports the release public key into a dedicated keyring, which `ansible-pull --verify-commit` uses to check each commit before running any tasks. To advance the candidate ref, the workflow signs a commit with the tree from `main`. Stable promotion uses the same signed commit.

## Which run applies a Change

A canary applies a Change on its first run in apply mode whose signed candidate ref includes the merge. The candidate workflow advances from `main` every six hours or on dispatch. After promotion, the rest of the class applies on its first run in apply mode that pulls a stable ref containing the Change. Promotion requires two successful runs in apply mode on the same commit, with zero changes on the second run. An offline host catches up on its next eligible pull.

At enrollment, put the host's Change groups in `host_pull_changes_groups` in its own rendered vars. Use group names for cohorts and keep the host roster in the inventory. To queue a Change, add an `id` and `group` entry to `host_pull_changes_plan` in the role's `vars/main.yml`. Put the local tasks in `tasks/changes/<id>.yml`. The role reads the plan in order. Check mode skips the queue. Verify the intended result before the task list finishes, and make the tasks safe to retry after a partial failure.

The role writes a local completion marker only after the tasks and notified handlers succeed. Later runs on that host report the receipt again and skip the task list. Keep the plan entry and task list in the published refs until every target has proved completion. Give a rollback or a revised Change its own ID.

## Classes and canaries

The operator chose one canary per class. The deployment-specifics document, kept outside this repository, gives each host name.

| Class | Canary | Pulls |
| --- | --- | --- |
| Linux | `<linux-canary>` | `candidate`, then `stable` for the rest |
| macOS | `<macos-canary>` | `macos/candidate`, then `macos/stable` for the rest |

The Linux bootstrap can enroll the storage hosts on the Linux refs. Windows has no pull entry play or schedule in this repository. The watcher keeps the controller timer until every host class that receives Changes has a working pull path.

## Failure scope per class

The recurring Ubuntu and macOS plays converge the agent account, its settings schedule, and the harness. Keep boot, disk, network, and data-store operations outside recurring convergence. Use a reviewed local task list for a supported one-time Change, and keep the operator's recovery access throughout rollout.

A bad run on a Linux host can break:

- SSH trust (`authorized_keys` and `known_hosts`), which locks operators out.
- The agent account's groups, shell, or linger setting, which makes agent launches fail.
- The user timers and the pull timer itself, which stops convergence on that host.
- Alloy, which silences telemetry and the alert for that host.
- A tool pin, which stops the agent command-line tool from starting.

The recurring roles leave boot, disks, the Grand Unified boot loader menu, the virtual-machine bridge, Docker Engine, and the data services alone.

On macOS, a bad run can break:

- The root-owned LaunchDaemons and the pinned Python tree, which stops the daemon.
- The agent account, which loses its setup.
- SSH trust, which locks operators out.

The set has no disk, FileVault, or network role. The daemon runs as the operations account and the local play uses passwordless sudo.

On both classes the canary meets a fault first. A bad commit that passes the canary still spreads to the class. Recovery then goes through the controller over SSH, which remains available for that purpose. Each class keeps one working operator key path until convergence has run clean for a while. A role that edits SSH trust must keep the access that the pull run itself needs.

## Drift and run results in Loki

The wrapper appends results to `/var/log/host-pull/host-pull.jsonl`. Reapply the host pull bootstrap to install the version that records the `changes` field. On Linux agent hosts, inventory configures Alloy to send that file unchanged to Loki as service `host-pull` with the `host` attribute. Configure the same input for the other hosts before using proof there.

For proof, run `playbooks/host-pull-proof.yml` with `host_pull_proof_change` and `host_pull_proof_hosts`, a nonempty list of the target names as Alloy reports them. Loki must have a successful run in apply mode with the exact Change ID for each target in the past seven days. A missing receipt leaves proof pending. Each host with evidence receives a `PROOF host-pull PASS` line.

## Alerts

Grafana provisions the `host-pull` rule group over Loki. It has three rules:

- **Drift:** a run reports `changed > 0` at the same commit as its previous run.
- **Failed run:** a run reports `ok=false` or failed tasks. A signature failure counts too.
- **Silent host:** a host that reported within the last seven days stops reporting for three hours.

## Rollout order

1. Bootstrap the canaries in check mode and read their results in Loki. Enable apply mode after their drift reports are clean.
1. Merge a harmless Change targeting the canary, advance the candidate ref, and check that the next pull applies it. Run the Change's proof from Loki.
1. Turn on the rest of each class one host at a time. Prove a Change on every controller-managed host before retiring its timer.
1. Once every class passes, the watcher stops scheduling controller applies and disables the controller timer. Check the watcher log after the switch for the absence of controller timer runs. The watcher and its timer configuration live outside this repository.
1. Decide whether deploys join.

## Undo

Remove the pull timer or LaunchDaemon from a host. The existing `agent_reconverge` schedule stays in place. To return to the controller as the only path, remove the units from every host. The operator's way back is a scheduled controller run.

## Verification

Use the canary Change and the watcher's first pass after the switch to verify delivery and retirement.
