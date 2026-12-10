---
type: Architecture Overview
title: Constraints
description: Build, dependency, and HTTP constraints for the events service.
tags: [architecture, events]
status: stable
---

# 2. Constraints

- Bazel builds `//factory/events/cmd/tbhbdev-events` and checks module dependencies with `//factory/events:go_arch_lint_test`. The [import contract](../../../events/.go-arch-lint.yml) keeps command wiring, transport, and domain policy in separate packages.
- The public `envelope` package depends on the Go standard library. Callers import it directly to share the event contract.
- The health server starts without a message broker, a database, or a registry. The webhook handler requires a signing secret and a caller-supplied store.
- The handler limits an incoming GitHub request to 6 MiB. For a body larger than 960 KiB, intake creates a projection for the envelope. [Cross-cutting concepts](08-crosscutting-concepts.md)
