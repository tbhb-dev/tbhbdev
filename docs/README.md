# `docs/`

Repository-wide documentation, architecture notes, and decision records belong here.
Contributors and automation read `docs/`. Products depend on `lib/` only and must not use `factory/` internals. The factory must not depend on a product.

## Index

- [Project glossary](glossary.md) — Definitions of core terms used across the repository.
- [Agent models](agent-models/README.md) — Model roster and observations.
- [Constitution](constitution/README.md) — Full draft text of the factory constitution.
- [Models](models/README.md) — Formal and semi-formal system models.

### Practices

- [Command-line UX for agents](standards/ux-cli-agent.md) — Rules for command output and repeatable writes.
- [Standard for writing standards](standards/standards.md) — How to write and change a repository standard.
- [Go performance standard](standards/go-performance.md) — Startup, allocation, size, and timing budgets for the Go command-line tool.
- [Configuration standard](standards/configuration.md) — Layers, permissions, and origins for command-line tool settings.
- [Human command-line experience](standards/ux-cli-human.md) — Help, flags, errors, and accessible terminal output.
- [Go standard](standards/go.md) — Go module, toolchain, size, and error-handling rules.
- [Go boundaries standard](standards/go-boundaries.md) — Go package layering, module placement, and import rules.
- [Go security standard](standards/go-security.md) — Go rules for secrets, input checks, outbound calls, permissions, and vulnerability scans.
