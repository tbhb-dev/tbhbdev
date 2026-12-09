---
type: Design Appendix
title: Go sections for loop briefs
description: Give build, review and CI-fix runs the Go rules and evidence they need.
tags: [cli, go, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Go sections for loop briefs

[Design overview](README.md)

B1 stages all three sections behind a default-off switch. B2 stages `go.txt` under the same selection. Until B3 passes, only evaluation runs opt in. After activation, the loop scripts select these sections for a change touching Go source, a Go module, its Bazel rules, or its checks. At build time use the issue's Touches. At review and CI-fix time also inspect the changed paths, including removed files. Render the labels and module paths for that change into the brief. Keep the normal issue Outcome, Verification, tier, and delta instructions. Checkout-relative references must resolve. For each command-line section, cite the merged page under `factory/cli/docs/architecture/` or give its Go bootstrap issue and supply the source design page. On merge that source becomes a link. Vale and links check sections until DOC1 supplies `arc42_docs`. [Section issues](H-bootstrap-checks.md) [Standards](Q-standards.md)

For an evaluation run, pass `--attr tbhb.brief.go-sections=true` to `tbhbdev agent launch`.
Builds take paths from the issue's `Touches` line.
For a review or a build with `--role ci_fix`, also pass `--attr tbhb.brief.go-base=REF`.
Use the ref or commit that the pull request targets and make it available in the run checkout.
The run host uses the diff from its merge base with the pinned head, including deletions.

## build-issue.v4

> Read the brief’s exact checkout paths. The renderer lists the relevant pages under `docs/standards/` individually, including `docs/standards/ux-cli-human.md`, `docs/standards/ux-cli-agent.md` and `docs/standards/configuration.md` for those surfaces. Read the arc42 pages for the affected module and cite rules by ID. Record the property, safety or liveness, assumptions, and witness before editing. B1 tests those required fields in the build record. State the property and caller contract before editing. Limit command code to parsing and dispatch. Put policy and its interface in the domain, write IO in the adapter, and add the exact arch edge with the package. Use the existing runner, rooted file API, and test helpers.
>
> Exercise the command as the caller runs it. Record each Verification result and its target. Follow the [repository build rules](../../../../AGENTS.md#build-rules) before the first push. Commit the work first. At that commit run these stages in order, then push.
>
> 1. `bazelisk run //:preflight -- --check affected-tests`
> 2. `bazelisk run //:preflight -- --check gazelle`
> 3. `bazelisk run //:preflight -- --check prose`
> 4. `bazelisk run //:preflight -- --check lint-baselines`
>
> If a stage fails, fix the code, commit again, and rerun that stage. CI runs the full check. If CI names a failing stage, rerun that stage locally with `bazelisk run //:preflight -- --check <stage>`.

## Review brief format

D1b puts D1’s base-to-head artifact diff in every generic and Go review brief, in both initial, and delta rounds. Match the artifact to the reviewed commits. Show a missing report explicitly. This evidence is independent of the Go switch.

> Read the same Go standards and the module's arc42 pages. Walk from the command to the domain and adapter. Check each changed edge, the source of settings, error/status mapping and the public output. Read the property and its counterexample. Check the real process where a caller depends on bytes, signals, or status.
>
> Run Gazelle and check its diff. Run the affected module's Bazel tests and the targets cited in Verification. Compare evidence with the issue, including branch coverage and performance budgets. Apply the Go review instructions within the existing review tier and round. Cite the path, observed behavior, and check for each finding.

## ci-fix.v8

> Read the module's arc42 pages, `docs/standards/go*.md` and the matching rule for the failing target. Reproduce with `bazelisk test <failing-label> --test_output=errors`. Identify the import edge, analyzer diagnostic, stale generated input, failing property or budget, and fix its cause. For a budget regression, compare the measured count with the pinned baseline before changing the threshold.
>
> Run Gazelle, inspect its diff and run the failing label again, `//:gazelle_test` and the module's affected Bazel tests. Report the before/after result. Keep mutation, stress, timed fuzz and wall-clock benchmarks on their nightly jobs.

## Go review instructions

Place this text beside the existing lenses in `factory/cli/src/tbhbdev/review/review_prompt_data/`:

```text
### Go
- G1 Does the command translate arguments into a typed request? Does the domain own its interfaces, with SDK and process calls confined to adapters?
- G2 Can the model validate supplied data without IO? Does only config/load read settings, preserve origins and reject surplus keys?
- G3 Do wrapping and error types preserve cause, code, fix and exit class? Do the actual stdout, stderr and status match the caller's contract?
- G4 Which property fails on a bad transition? Do race, branch coverage, fuzz seeds and a built-binary fixture exercise that boundary?
- G5 Can help, version and hook dispatch start without eager setup? Do import, init, allocation and size checks cover the change?
- G6 Does Gazelle produce a clean tree? Do module, arch, modern Go and nogo checks pass on the changed packages and their tests?
```

The resource glob already includes text files. Extend the instructions selection in `review/review_prompt.py` and its caller so Go-touching changes render these instructions once. Check each template against Go-only, mixed and non-Go fixtures, including delta review and a CI failure. Verify the ordinary lenses and delta text still render. [Template and lens issues](H-bootstrap-tooling.md)

## B3 measures the briefs before activation

Freeze the first reviewed main commit containing the repository reader (16), checked module roots, class dispatch and linked fixture (12a), T2 to T3, U1, and T6. Record its commit hash and the task patches. Supply a test-only read command over the reader and a timed test in the fixture. Use generic briefs to build these prerequisites. Run each task without a settled public command name.

The evaluation tool runs the prototype and records its logs and scores. Check subscription meters before each batch and use subscription capacity only. Fix the model and effort to the live loop settings for both arms.

| Measurement | Runs and scoring |
| --- | --- |
| Consumption | Compare the exact standard paths in each rendered brief with files opened in the command log for that run. Record omissions by rule ID. |
| Build effect | Tasks that tempt a domain environment read, a direct command print, a mock-only interface, a read without JSON, a fourth command level and a time-dependent test without `synctest`. Run generic and Go briefs twice per task (24 runs). Score arch, `nogo`, `golangci`, golden files, and budgets first. Record violations, first-try passes and rounds to green. A different model judges the remaining rubric. |
| Review recall | With the review loop model, review eight seeded diffs and two clean diffs with and without `go.txt` (20 runs). Count found defects, misses and false blocking findings against the answer key. |
| Cost and tuning | Record tokens and elapsed time per run. Remove one section at a time and rescore. Shorten or cut sections whose removal preserves the score. Turn repeatedly missed rules into checks. |

Enable the live sections and lens only when the Go build arm has no more violations or rounds to green than the generic arm and uses at most 1.5 times its tokens across the matched runs. Save the comparison and switch state. Keep generic selection on a failed gate. Rerun on every standard or template change before activating the changed version. [Epic sequence](H-bootstrap-epic.md)
