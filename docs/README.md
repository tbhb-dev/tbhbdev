# `docs/`

Repository-wide documentation, architecture notes, and decision records belong here.
Contributors and automation read `docs/`. Products depend on `lib/` only and must not use `factory/` internals. The factory must not depend on a product.

## Index

- [Project glossary](glossary.md) — Definitions of core terms used across the repository.
- [Agent models](agent-models/README.md) — Model roster and observations.
- [Constitution](constitution/README.md) — Full draft text of the factory constitution.
- [Decision records](decisions/index.md). Choices and their consequences.
- [Models](models/README.md) — Formal and semi-formal system models.

### Architecture

- [Agent capacity](architecture/agent-capacity/index.md) — Arc42 pages for agent capacity.
- [API](architecture/api/index.md) — Arc42 pages for the factory API service.
- [Command-line tool](architecture/cli/index.md) — Arc42 pages for `tbhbdev-next`, the Go command-line tool.
- [Events](architecture/events/README.md) — Arc42 pages for the events service.
- [Factory](architecture/factory/01-introduction-and-goals.md) — Introduction and goals of the factory architecture.
- [Metrics](architecture/metrics/README.md) — Arc42 pages for the GitHub metrics service.
- [Web](architecture/web/index.md) — Arc42 pages for the web application.
- [Workflows](architecture/workflows/README.md) — Arc42 pages for the workflow engine.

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

- [Read agent account usage from Mimir](runbooks/agent-account-usage-from-mimir.md) — Query plan window usage with Grafana Explore or its HTTP API.
