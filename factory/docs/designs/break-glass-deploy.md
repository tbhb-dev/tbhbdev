---
type: Design Draft
title: Break-glass deploy
description: A manual path that deploys a hotfix build of any component while a defect stops the PR workflow, with its faults tree.
tags: [release, deploy, break-glass, design]
status: draft
owner: tools
updated: "2026-12-12"
decisions_open: 0
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Break-glass deploy

## Problem

The pull request and release workflows run on Temporal, and they deploy the `factory/workflows` container. A defect in the PR workflow blocks its own fix.

## Release path and the break-glass path

The normal path is a merged pull request, a release with a `release-image.json` asset, `promote` signing the `dqt` lock, and each agent rolling the lock out. The `prd` lock follows once `dqt` passes.

The break-glass path skips the first two steps. The operator supplies an image reference with a digest for an image already in the registry, and `tbhbdev-deploy break-glass` signs a lock for one component and one environment with the key `promote` uses. The agents verify and roll it out as any other lock, including the health check and the rollback.

## Who runs it, what it takes, what it leaves

- **Who:** the operator runs it on the machine that serves locks, from the account that can read the lock-signing key.
- **What it takes:** the promote configuration file, the environment (`dqt` or `prd`) and a component name from that file. It also takes an image reference pinned with `@sha256:`, plus a reason in words.
- **What it leaves:** a line in `break-glass.jsonl` in the lock directory with the time, operator, environment, component, image, and reason. It also creates `hold-ENVIRONMENT` with a copy of that line, so `promote` stops replacing that environment's lock. After the backport merges, the operator deletes the hold and promotion resumes from the newest releases.

A break-glass lock covers one component. Agents skip the components a lock leaves out, so nothing else changes.

## Faults tree

Top event: a host keeps running the defective build.

- The PR workflow can't merge the fix.
  - The PR workflow has a defect and the fix waits behind it. **Break-glass:** deploy a build of the fix by hand.
  - The Temporal service is down. **Break-glass:** the same command, which runs without a workflow.
- The release workflow fails to publish.
  - The release workflow has a defect. **Break-glass:** the same command.
  - The registry has no image for the fix. **Not covered:** push the image first, as the runbook says.
- The operator has no signing path.
  - The signing key is unreadable by the operator. **Not covered:** the key holder runs the command.
- The agent rejects the lock.
  - The image isn't pinned by digest. **Refused by the command** before it signs.
  - The component has no Compose entry or check URL. **Refused by the agent**, with the missing name in its log.
  - The health check fails. **The agent rolls back** and the result shows in `GET /v1/applied`.
- Promotion overwrites the fix.
  - `promote` writes a newer lock. **Prevented by the hold** the command creates.
- The record goes missing.
  - Nobody notes the deploy. **Covered by `break-glass.jsonl`**, which the runbook has the operator copy into the backport pull request.

## Not in scope

Automation that triggers the path, approval by a second person, and signing from a machine other than the lock server come later.

## Related

- [Break-glass deploy runbook](../../../docs/runbooks/break-glass-deploy.md)
- [Deploy agent](../../deploy/README.md)
