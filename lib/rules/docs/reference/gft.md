---
description: The `gft_lint_test` macro, its schemas, lint rules, and counts.
status: stable
tags: [formal-methods, bazel]
title: Macro for goal-function trees
type: Reference
generated:
  - role: generated
    harness: codex:0.171.0
    model: openai:gpt-6.2-sol
    at: "2026-12-10T21:59:40Z"
---

# Macro for goal-function trees

Load `gft_lint_test` from `@tbhb_rules_gft//:defs.bzl`.

```starlark
gft_lint_test(
    name = "model_test",
    tree = ["intake.json", "review.json"],
    state_variables = "state_variables.json",
    fault_tree = "fault_tree.json",
    expect = {"nodes": 7, "phases": 2, "triggers": 2, "fault_tree_leaves": 2, "state_variables": 2, "errors": 0, "implicit_dont_act": 2},
)
```

## Arguments

- `tree` lists the tree fragment files. Each file is one phase or one shared fragment.
- `state_variables` is the state variable registry. `fault_tree` is the fault tree.
- `expect` names each count the lint must report. It needs the seven keys below and nothing else. The macro refuses any other set.
- Other keywords, such as `tags` and `size`, go to the test.

## What the test does

1. CUE vets each tree file against `#Fragment`, the registry against `#Registry`, and the fault tree against `#FaultTree`. Each definition rejects any field it doesn't name. A failed vet stops the test.

2. The lint loads all the files as one model and runs every rule.

3. The test fails when a count differs from `expect`. It then prints every count, each lint error, and each count that differs:

   ```text
   gft_lint: nodes 7
   gft_lint: error unresolved-child MERGE: child MERGE-GONE is no node
   gft_lint: FAIL errors: expected 0, got 1
   ```

   A passing run prints `gft_lint: ok`.

## Counts

| Key | Counts |
| --- | --- |
| `nodes` | Nodes in all the tree files. |
| `phases` | Tree files, which cover the phases and the shared fragments. |
| `triggers` | Triggers on all the nodes. |
| `fault_tree_leaves` | Fault-tree events that have no children. |
| `state_variables` | Entries in the registry. |
| `errors` | Findings of all the lint rules. |
| `implicit_dont_act` | Nodes marked `implicit_dont_act`. |

A model with a known error sets `errors` to the number of findings it has. The test then passes on those findings.

## Data formats

The schemas are in `private/gft.cue`. The data files are JSON.

- A tree file is `{"fragment": name, "nodes": [...]}`.
- A node has an `id`, a `function`, and an `output`. The `output` is a state vector. It maps each state variable to the value or list of values that count as success.
- A node may add `children` (node ids from this file or another), `gate` (`AND` by default, or `OR` for alternatives), `role` (`sense`, `decide`, or `respond`), `detection`, `implicit_dont_act`, and `triggers`. A trigger is `{"id", "leaf"}`, and `leaf` names a fault-tree event.
- The registry is `{"variables": [{"id", "description"}]}`. It leaves each variable's type unspecified.
- The fault tree is `{"top_events": [ids], "events": [...]}`. An event has an `id` and a `description`, and may name `variables`. An event with `children` also needs a `gate`. An event without children is a leaf and has no gate.

## Lint rules

| Rule | Reports |
| --- | --- |
| `unique-node-id` | Duplicate node ids across the tree files. |
| `unresolved-child` | Child ids that match no node. |
| `unregistered-variable` | State variables missing from the registry and used in a node output or fault-tree event. |
| `unique-trigger-id` | Duplicate trigger ids across the tree files. |
| `trigger-leaf` | Triggers whose `leaf` names a missing event or an event with children. |
| `unique-state-variable-id` | Duplicate state variable ids in the registry. |
| `unique-event-id` | Duplicate event ids in the fault tree. |
| `unresolved-event` | Fault-tree child or top event ids that match no event. |
| `implicit-dont-act-role` | Nodes marked `implicit_dont_act` whose role is missing or differs from `decide`. |
| `node-cycle` | The ids on a cycle in the node child references. |
| `undetected-path` | Bottom nodes with at least one path to a root without a detection. |
| `series-order` | Nodes with an `AND` gate whose children with roles appear out of sense, decide, respond order. |
| `unused-variable` | Registry entries unused by node outputs and fault-tree events. |

Each rule is a function in `RULES` in `private/gft_lint.py`. It returns its findings and has its own case in the unit test. A later rule adds one entry and one case. A finding prints as `error RULE SUBJECT: message`.

For detection, a root is a node without parents across the assembled fragments. A detection on the root, on the bottom node, or anywhere between them covers that path. The lint reports each bottom node with an uncovered path once.

For an explicit or implicit `AND` gate, the series rule checks the relative order of the roles on direct children in the file.
