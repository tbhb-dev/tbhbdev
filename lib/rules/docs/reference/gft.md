---
description: The `gft_lint_test` macro, its schemas, lint rules, and counts.
status: stable
tags: [formal-methods, bazel]
title: Goal-function tree macro reference
type: Reference
---

# Goal-function tree macro reference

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
| `unique-node-id` | A node id used more than once, across all the tree files. |
| `unresolved-child` | A child id that matches no node. |
| `unregistered-variable` | A state variable in a node output or a fault-tree event that the registry doesn't list. |

Each rule is a function in `RULES` in `private/gft_lint.py`. It returns its findings and has its own case in the unit test. A later rule adds one entry and one case. A finding prints as `error RULE SUBJECT: message`.

## Next rules

Schemas cover the whole data format, but the lint has fewer rules than the data could support. Today it checks node ids, child references, and variable registration. Rules for the following checks come next:

- Detection on every path from a bottom node to the top.
- Triggers that name a fault-tree leaf.
- Unique trigger, state variable, and fault-tree event ids.
- Fault-tree children and top events that resolve.
- Cycles in the node children.
- A decide role on each node marked with an implicit don't-act decision.

After them come the series order of sense, decide, and respond, and a check for registered variables that no node or event uses. The fault-tree cut sets, the cross-check with the hazard and failure-mode analyses, and the reports follow later.

Unit tests of the lint and the fixtures in `tests/` cover a failed count. Bazel-level proofs, which run a failing target and match its output, arrive with the rest.
