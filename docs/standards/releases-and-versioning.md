---
type: Standard
id: releases-and-versioning
practice: software-development
title: Releases and versioning standard
description: Release from main, stamp builds from the commit, tag modules, record host holds, and compare hosts with version-check.
status: active
owner: tools
updated: "2026-12-08"
---

# Releases and versioning standard

## Purpose

Use this standard to make every release name one reviewed commit, so that a reader can tell which build runs on each host.
It sets the rules for release from main, build stamps, module tags, host holds, and `version-check`.

## Scope

This standard applies to every release of a build, module, or asset from this repository, in any language.
Rule IDs use the prefix `releases-and-versioning`.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `releases-and-versioning-001` | `must` | Release a commit that a reviewer accepted on main and that passed its checks. | Each release traces to code that review accepted. | Pull request review and the release workflow's commit verification |
| `releases-and-versioning-002` | `must` | Take a build's version and commit from the commit alone, through stable workspace status keys, with no clock, host, or branch input. | One commit always produces byte-identical builds. | `release-assets` CI job (builds twice and compares) |
| `releases-and-versioning-003` | `must` | Report an unstamped build as `dev` and `unknown`, and never run Git at startup to find the version. | A local build can't claim a release identity, and startup avoids a Git process. | Pull request review |
| `releases-and-versioning-004` | `must` | Tag each published module with an annotated tag in the form `<module-path>/vMAJOR.MINOR.PATCH` on a commit on main, and serialize tag writes for each prefix. | A consumer resolves one module version to one commit. | Pull request review of the release workflow |
| `releases-and-versioning-005` | `must` | Never move or delete a published tag. Reuse a tag only when it peels to the same commit. | A published version is immutable. | Tag rulesets and pull request review |
| `releases-and-versioning-006` | `must` | Record each host that stays on an older build as a hold with the reason, and the build it keeps. | A stale host is a decision and not an accident. | Pull request review |
| `releases-and-versioning-007` | `must` | End a hold when the host reports the released build and not before. | A hold lasts as long as its reason. | Pull request review |
| `releases-and-versioning-008` | `must` | Run `version-check --expect <commit>` against the hosts after each release, and treat any state other than `ok` as an open release task unless a hold covers the host. | The release isn't done until every host runs it or has a recorded reason. | Pull request review |

**Retired IDs (never reused):** none.

## How it's checked

The `release-assets` CI job builds the release assets twice from one commit in separate output bases and compares them.
Reviewers check the other rules against the change that adds or alters a release workflow, a stamp, or a hold.
`version-check` is read-only and exits 0 when every host is `ok`, 1 when a host is stale or unknown, 2 for a usage error, and 3 when a host is unreachable and none is stale.
A rule that cites pull request review has no automated check yet. When one exists, replace the entry with its test target or job.

## Exceptions

- `releases-and-versioning-002`: the Python entry point's `tbhbdev/_build.py` stamp isn't written by any build yet. A wheel install reports `unknown`. A follow-up wires the stamp into the Python build, and the exception ends then.
- `releases-and-versioning-004` and `releases-and-versioning-005`: only the event gateway and rules releases have a tag-writing workflow. The other modules have no release workflow, and no tag ruleset covers their prefixes. A follow-up adds each workflow and ruleset before the module's first release.
- `releases-and-versioning-006`: no hold record exists yet, so holds live in the pull request that creates them. A follow-up chooses a recorded location.

## Related

- [Standard for writing standards](standards.md)
- [Go standard](go.md)
- [Go performance standard](go-performance.md)
- [Repository instructions](../../AGENTS.md)
