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

Operators run plays by hand, or through the apply controller for each Change. Only the `agent_reconverge` role runs on a schedule, every 15 minutes, and it converges one account's settings. Between plays, hosts drift. Nobody sees the drift until the next play touches the host.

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

On Linux a systemd timer starts the run. On macOS a LaunchDaemon does. Both start a run every 30 minutes, with a random delay of up to 5 minutes. The `agent_reconverge` role installs them next to its own units, which keep their 15-minute schedule. Each run does four things in order:

1. It fetches the ref with `ansible-pull`. The run omits `--only-if-changed`, so an unchanged commit still runs and the run undoes a hand edit on the host.
1. It checks the signature of the commit with `--verify-commit`. An unsigned or unknown commit ends the run with a failure result.
1. It applies `playbooks/converge-<class>.yml`, which lists the convergence role set in the next section. Each play targets `localhost`.
1. It writes one JSON line to the result log with these fields: host, class, ref, commit, outcome, count of changed tasks, count of failed tasks, names of changed roles, and duration.

A lock file stops overlapping runs. After 20 minutes the timer stops the run and writes a `timeout` result.

## Private inputs for the local plays

Each `converge-<class>` play targets `localhost`, and the controller's inventory isn't loaded for it. The pulled clone is public and has none of the private inputs. They live in the private companion repository, kept outside this repository. It supplies the inventory with host groups such as `agent_hosts`, the per-host variables, and the SSH trust file next to the inventory. The `ssh_host_keys` role needs the `agent_hosts` group and finds the trust file through the inventory directory. Every role in the set gets its required options from the same inventory. The `agent_reconverge` role, for one, requires `agent_reconverge_clone`, the path of the agent-config clone relative to the account home, and has no default.

Each host keeps a local copy of that private inventory and trust file, owned by root, at a fixed path outside the pulled clone. The copy keeps the companion's layout and puts the trust file beside the inventory directory. The pull run passes the copy to `ansible-pull` as its inventory and loads the per-host variables from it. The roles then see the same groups and values as a controller run.

The controller delivers the copy over SSH, as a Change, before anyone enables the first pull timer. A new host gets its copy during onboarding. After that, any change to the companion's inventory or trust file needs a new delivery to every host, and a host that missed one runs on its old copy. A first task in the play asserts the required options and the presence of the trust file. A host without its copy or its options ends the run with a failure result before any role runs, and the failed-run alert reports it. The copy contains references to secrets and no secret values. A host never fetches private data at run time.

## Signer trust for root

`ansible-pull` runs as root, from a service that sets its own `GNUPGHOME`. `--verify-commit` checks the signature against the keyring in that directory, not the agent account's keyring and not root's default home keyring. A host pulls two kinds of signed object.

- **A merge on `main`.** GitHub signs merges with an OpenPGP key. The signing role configures agents to sign with SSH keys, which `--verify-commit` can't check against a keyring. The service keyring needs GitHub's public key, and the pulled `main` tip must be a merge commit that GitHub made. `--verify-commit` checks a branch commit as a commit.
- **The `converged-<class>` tag.** The promotion step signs it with the promotion key. The service keyring needs that key as well. An annotated tag is checked as a tag, with a separate Git command from the one for a commit, and the run must verify the object that its ref names.

Before anyone enables the first pull timer, a bootstrap step imports both public keys into the keyring at the service's `GNUPGHOME` on each host. The role that installs the timer keeps them in place on every run, and a check in the role confirms that the service reads the keyring that holds them. The keys come from this repository, with fingerprints pinned in the role defaults. A host never fetches trust from the network at run time. A run whose commit isn't signed by one of these keys fails before it applies any role. Rotating a key is a Change. It adds the new key first and removes the old key once every host has run clean.

## Which ref a host pulls

The canary pulls `main`. The other hosts of its class pull the signed tag `converged-<class>`. A promotion step moves the tag to the canary's last commit after the canary passes two runs in a row, with at least one of them on that commit. When a canary run fails, the tag stays on the last good commit. To undo a promotion, move the tag back.

## Classes and canaries

The operator chose one canary per class. The deployment-specifics document, kept outside this repository, gives each host name.

| Class | Canary | Pulls |
| --- | --- | --- |
| Linux | `<linux-canary>` | `main` |
| macOS | `<macos-canary>` | `main` |

A new role version or pinned ref runs on the canary first. The other hosts of the class follow once the canary's run passes. Network-attached storage hosts and Windows hosts are outside this slice. They stay on the controller until the operator picks a canary for them.

## Failure scope per class

The convergence role set holds the roles for the agent account, its settings schedule, the agent command-line tools, SSH trust, and telemetry. Roles for boot, disks, networking, and data stores stay out of the pull. Those roles run from the controller with a Change.

A bad run on a Linux host can break:

- SSH trust (`authorized_keys` and `known_hosts`), which locks operators out.
- The agent account's groups, shell, or linger setting, which makes agent launches fail.
- The user timers and the pull timer itself, which stops convergence on that host.
- Alloy, which silences telemetry and the alert for that host.
- A tool pin, which stops the agent command-line tool from starting.

The set leaves out boot, disks, the Grand Unified boot loader menu, the virtual-machine bridge, Docker Engine, and the data services. A bad run can't make a host fail to boot or drop it off the network.

On macOS, a bad run can break:

- The root-owned LaunchDaemons and the pinned Python tree, which stops the daemon.
- The agent account, which loses its setup.
- SSH trust, which locks operators out.

The set has no disk, FileVault, or network role. The daemon runs as root from its own property list and doesn't need a sudo password.

On both classes the canary meets a fault first. A bad commit that passes the canary still spreads to the class. Recovery then goes through the controller over SSH, which remains available for that purpose. Each class keeps one working operator key path until convergence has run clean for a while. A role that edits SSH trust must keep the access that the pull run itself needs.

## Drift and run results in Loki

Every run appends its result line to a log on the host. Alloy reads that file with the `otel-json` format that `host_telemetry_log_files` supports, and sends the lines to Loki as service `host-converge` with labels for the host and the class. Linux hosts already run Alloy. For macOS, the inventory adds the log path to the same list.

After a host's first clean run, any run with `changed > 0` is drift. Its line lists the changed roles, so a dashboard panel can show what drifted and where. Because the run has already corrected the drift, the alert only tells a person what to look into.

## Alerts

Grafana provisions the rule group `host-converge` next to the o11y rules, over Loki. It has three rules:

- **Drift:** a host reports `changed > 0` in two runs in a row. One change is a normal rollout. Two in a row means something keeps rewriting a setting. Severity: warning.
- **Failed run:** a host reports `failed > 0` or an `outcome` other than `ok`. A signature failure counts too. The rule matches on the first such line. Severity: critical for a canary and warning for other hosts.
- **Silent host:** a host doesn't send a line within 90 minutes, which is three intervals. The rule also covers a dead timer, a dead Alloy, and an offline host. Severity: warning.

The no-data state is Alerting, as in the stack's service-down rule. A silent Loki then matches too.

## Rollout order

1. Land this design. Add the `converge-<class>` playbooks and the result line, and run them on the canaries with `--check --diff`. Read the results in Loki.
1. Apply on the canaries and watch them for one week.
1. Turn on the rest of each class, one host at a time.
1. Decide whether deploys join.

## Undo

Remove the pull timer or LaunchDaemon from a host. The existing `agent_reconverge` schedule stays in place. To return to the controller as the only path, remove the units from every host. The operator's way back is a scheduled controller run.

## Verification

An independent review approves this design.
