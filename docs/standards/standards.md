# Standard for writing standards

## Purpose

Use this standard to write rules that authors can follow and reviewers can check.
Stable rule IDs let a check, review, or exception refer to the same rule as its wording evolves.

## Scope

This standard applies to new and revised standards in `docs/standards/`, including this page.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `standards-001` | `must` | Use the six section headings on this page in the same order. | Readers can find the same information in the same place on each page. | Pull request review |
| `standards-002` | `must` | Assign each rule a unique ID in the form `<standard-id>-NNN`, where `NNN` is a three-digit number. | A reference identifies one rule within the standards collection. | Pull request review |
| `standards-003` | `must` | Reserve a rule ID for the same rule throughout the standard's history. | An existing reference keeps its meaning when a rule changes or retires. | Pull request review against the previous version and the list of retired IDs |
| `standards-004` | `must` | Write each rule as one checkable statement. | A reviewer can give each obligation its own verdict. | Pull request review |
| `standards-005` | `must` | Give each rule a level of `must` or `should`. | The level tells readers whether the rule is mandatory or recommended. | Pull request review |
| `standards-006` | `must` | Give each rule a reason for the obligation it states. | Readers can judge whether a proposed change preserves the rule's purpose. | Pull request review |
| `standards-007` | `must` | Identify the check or review that verifies each rule in its `enforced_by` field. | Authors can find the check and see what evidence to provide. | Pull request review |

## How it's checked

Reviewers check each standard against this page. Keep a rule's ID when revising its wording. If a revision replaces the original obligation with a different one, assign a new ID and retire the old one.
List retired IDs under **Retired IDs (never reused)** at the end of the Rules section.

For an automated check, put the test target or lint rule in `enforced_by`. For a manual check, cite the review that performs it.

## Exceptions

A `must` rule requires compliance unless an applicable exception allows a departure. A `should` rule allows a departure when the author explains the reason.
Record each exception under Exceptions with its rule ID, scope, and reason. If a standard has no exceptions, state that here.

This standard has no exceptions.

## Related

- [Go testing standard](go-testing.md)
- [Repository instructions](../../AGENTS.md)
- [Constitution](../constitution/README.md)
- [Human command-line experience](ux-cli-human.md)
