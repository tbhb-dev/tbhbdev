# `docs/`

Repository-wide documentation, architecture notes, and decision records belong here.
Contributors and automation read `docs/`. Products depend on `lib/` only and must not use `factory/` internals. The factory must not depend on a product.

## Index

- [Project glossary](glossary.md) — Definitions of core terms used across the repository.
- [Agent models](agent-models/README.md) — Model roster and observations.
- [Agent capacity architecture](architecture/agent-capacity/index.md) — The arc42 architecture of the agent-capacity service.
- [Events architecture](architecture/events/README.md) — The arc42 architecture of the events service.
- [Factory API architecture](architecture/api/index.md) — API design, decisions, and diagrams.
- [Constitution](constitution/README.md) — Full draft text of the factory constitution.
- [CLI architecture](architecture/cli/index.md) — The architecture of the `tbhbdev-next` command-line tool.
- [Decision records](decisions/index.md). Choices and their consequences.
- [Events service architecture](architecture/events/README.md) — Service design, deployment, and decisions.
- [Factory architecture](architecture/factory/index.md) — Scope and shared workspace.
- [GitHub metrics architecture](architecture/metrics/README.md). Service design, diagrams, and decisions.
- [Models](models/README.md) — Formal and semi-formal system models.
- [Web architecture](architecture/web/index.md) — The web app's architecture and design decisions.
- [Workflows architecture](architecture/workflows/README.md) — The arc42 architecture of the workflow engine.

### Designs

- [Break-glass deploy](designs/break-glass-deploy.md) — Manual hotfix deployment during a pull request workflow outage.
- [Factory database schema](designs/factory-database-schema.md) — PostgreSQL schema and backfill plan for factory records.

### Practices

- [Command-line UX for agents](standards/ux-cli-agent.md) — Rules for command output and repeatable writes.
- [Standard for writing standards](standards/standards.md) — How to write and change a repository standard.
- [Go performance standard](standards/go-performance.md) — Startup, allocation, size, and timing budgets for the Go command-line tool.
- [Go observability standard](standards/go-observability.md) — Go rules for slog, OpenTelemetry, middleware, and the log export to Loki.
- [Configuration standard](standards/configuration.md) — Layers, permissions, and origins for command-line tool settings.
- [Human command-line experience](standards/ux-cli-human.md) — Help, flags, errors, and accessible terminal output.
- [Go standard](standards/go.md) — Go module, toolchain, size, and error-handling rules.
- [Go boundaries standard](standards/go-boundaries.md) — Go package layering, module placement, and import rules.
- [Time standard](standards/time.md) — Stored times in UTC, monotonic durations, and display in the operator's zone.
- [Security standard](standards/security.md) — Credential references, scans, inbound checks, timeouts, file modes, and security debt.

### Runbooks

- [Read one agent run in Grafana](runbooks/read-an-agent-run.md). Review all 15 panels and record any defects.
- [Read agent account usage from Mimir](runbooks/agent-account-usage-from-mimir.md) — Query plan window usage with Grafana Explore or its HTTP API.
