---
type: Architecture Overview
title: Constraints
description: Build, dependency, and HTTP constraints for the events service.
tags: [architecture, events]
status: stable
---

# 2. Constraints

- Bazel builds `//factory/events/cmd/tbhbdev-events` and checks module dependencies with `//factory/events:go_arch_lint_test`. The [import contract](../../../events/.go-arch-lint.yml) keeps command wiring, transport, and domain policy in separate packages.
- The public `envelope` package uses only the Go standard library. Its callers can share the event contract without starting the service.
- The health server starts without a message broker, a database, or a registry. The webhook handler requires a signing secret and a caller-supplied store.
- The webhook handler caps request bodies at 6 MiB. Intake projects bodies above 960 KiB before envelope encoding. See [Cross-cutting concepts](08-crosscutting-concepts.md).
