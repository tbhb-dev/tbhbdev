---
type: Standard
id: efficiency
practice: software-development
title: Efficiency standard
description: Five language-neutral rules that stop repeated external calls, sleeps in item loops, and one-use lists in Python and Go.
status: active
owner: tools
updated: "2026-12-09"
---

# Efficiency standard

## Purpose

Use this standard to keep a run from doing work twice.
One advance of the pull request loop made 11 `gh` calls in 11.1 seconds, and 4 of them were identical. Each rule cites the check or review that catches that kind of waste.

## Scope

This standard applies to Python and Go source, including tests, in this repository. The rules are language-neutral. The examples show both languages.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `efficiency-001` | `must` | Don't spawn `gh` with a literal command at the call site. Make each distinct call once per advance, through the shared helper, and pass the result on. | Each spawn costs a process start and a network round trip, and an identical call repeats that cost for the same answer. | `//factory/cli:ast_grep_efficiency` (`efficiency-001-py`) and pull request review for Go |
| `efficiency-002` | `must` | Fetch a set of items with one batched or list request, not one request per item. | One request for N items costs one round trip, while a request per item costs N. | Pull request review |
| `efficiency-003` | `must` | Don't sleep inside a loop over items. Wait on an event, or batch the work and wait once. | A sleep per item makes the run time grow with the item count, even when nothing is pending. | `//factory/cli:ast_grep_efficiency` (`efficiency-003-py`) and pull request review for Go |
| `efficiency-004` | `must` | Reuse the result of an identical read within a run instead of reading again. State the call count of a repeated flow in the pull request that changes it. | A reviewer can see that a flow doesn't repeat a read. | Pull request review |
| `efficiency-005` | `must` | Iterate a file or iterable directly. Don't call `readlines()`, and don't wrap an iterable in `list()` that one loop or one reducer consumes. | The copy stores every item in memory before the first item reaches the loop. | `//factory/cli:ast_grep_efficiency` (`efficiency-005-py`) and pull request review for Go |

**Retired IDs (never reused)**: none.

### Examples

Python breaches of `efficiency-001`, `efficiency-003`, and `efficiency-005`:

```python
for number in numbers:
    subprocess.run(["gh", "pr", "view", number], check=True)  # 001
    time.sleep(1)  # 003
lines = handle.readlines()  # 005
total = sum(list(values))  # 005
```

The same rules in Go:

```go
for _, number := range numbers {
	_ = exec.Command("gh", "pr", "view", number).Run() // 001
	time.Sleep(time.Second)                            // 003
}
```

To fix these, make one `gh pr list` call before the loop and wait on an event. Iterate `handle` and `values` directly. In Go, read with a `bufio.Scanner` instead of reading the whole file.

## How it's checked

The ast-grep rules `efficiency-001-py`, `efficiency-001-go`, `efficiency-003-py`, `efficiency-003-go`, and `efficiency-005-py` live in `lib/rules/lint/ast_grep/rules/efficiency/`. Each has rule tests, and `@tbhb_rules//lint/ast_grep:efficiency_planted_test` checks that a planted breach in each language is flagged.

`//factory/cli:ast_grep_efficiency` scans the Python package and lists the files that already breach a rule in `factory/cli/efficiency_baseline.txt`. The baseline may only shrink.
The Go rules aren't wired to a scan of the Go modules yet, so a reviewer checks Go for `efficiency-001`, `efficiency-003`, and `efficiency-005`. In every pull request, reviewers check `efficiency-002` and `efficiency-004`.

## Exceptions

A `must` rule requires compliance unless an applicable exception allows a departure. A `should` rule allows a departure when the author explains the reason.
Record an inline exception as `ast-grep-ignore: <rule-id> -- <reason>`.

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Python standard](python.md)
- [Go performance standard](go-performance.md)
- [Go standard](go.md)
