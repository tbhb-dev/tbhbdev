---
type: Standard
id: python-layout
practice: software-development
title: Python layout and build standard
description: Lay out each Python project with one lock, a `src` folder, and Bazel inputs that a clean sandbox can build.
status: active
owner: tools
updated: "2026-12-11"
---

# Python layout and build standard

## Purpose

Use this standard to lay out every Python project the same way, so that a reader who knows one project can find the parts of any other.
Stable rule IDs (`python-layout-NNN`) let reviews and build briefs cite the same obligation as the wording evolves.

## Scope

This standard covers the folders, packaging, and Bazel targets of any first-party Python project in this repository or another tbhb-dev repository.
The [Python standard](python.md) sets the language version, typing, and lint rules that these rules build on.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `python-layout-001` | `must` | Give each project one `pyproject.toml` that holds its metadata, dependencies, entry points, and tool configuration. | One file shows what the project is and how its checks run. | Pull request review |
| `python-layout-002` | `must` | Lock the dependencies of each project in one `uv.lock`, and let Bazel consume that lock. | Local work and builds resolve the same versions. | `//factory/cli:deptry_test` and pull request review |
| `python-layout-003` | `must` | Put importable code under `src/<package>` and tests under `tests`, with no test code under `src`. | The installed package never contains test code, and tests import what users import. | Pull request review |
| `python-layout-004` | `must` | Declare each command-line entry point under `[project.scripts]`, and give the module and function it calls. | A reader finds each way to start the project in one table. | Pull request review |
| `python-layout-005` | `must` | Record the entry points, the supported platforms, and the owner of the lock in the project README. | A new contributor learns what to run and who updates the lock. | Pull request review |
| `python-layout-006` | `must` | Declare each Bazel target's sources and data as inputs, and read only declared files. | A clean sandbox runs the tests from declared inputs alone. | Bazel sandbox and `gazelle` preflight stage |
| `python-layout-007` | `must` | Generate the Python `BUILD.bazel` dependencies with Gazelle, and add a manifest entry for each package it can't resolve. | Dependency lists written by hand drift from the imports. | `gazelle` preflight stage |
| `python-layout-008` | `must` | Install only wheels for the platforms the README declares, and build a source distribution only when no wheel exists. | A build on each supported platform doesn't need a compiler. | Pull request review |
| `python-layout-009` | `should` | Keep one package per project, and split a second package into its own project when it has its own entry point or release. | A project releases as one unit. | Pull request review |
| `python-layout-010` | `must` | Keep generated files out of `src` unless the build creates them and the README lists the generator. | A reader knows which files to edit. | Pull request review |

## How it's checked

`bazelisk run //:preflight -- --check gazelle` regenerates the build files and refuses a stale one. Reviewers check the rules that cite pull request review.

## Exceptions

This standard has no exceptions.

## Related

- [Python standard](python.md)
- [Bazel standard](bazel.md)
- [Dependencies standard](dependencies.md)
- [Go layout standard](go-layout.md)
