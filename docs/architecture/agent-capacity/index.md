# Architecture

The architecture of `agent-capacity`, which reads quota windows that track plan usage for agent tools and exports them as metrics, in numbered sections:

* [Introduction and goals](01-introduction-and-goals.md) - What the service does, who runs it, and the goals its import contract protects.
* [Constraints](02-constraints.md) - The module layout, the import contract, and the Bazel checks.
* [Context and scope](03-context-and-scope.md) - The agent tools, host files, and collector around the service.
* [Solution strategy](04-solution-strategy.md) - The wiring, domain, and adapter layers, and a contract that denies each edge it doesn't list.
* [Building block view](05-building-block-view.md) - Every package and the edges the architecture check allows.
* [Runtime view](06-runtime-view.md) - How a hook, a quota probe, and `serve` move a reading to a metric.
* [Deployment view](07-deployment-view.md) - The container image and its mounts.
* [Cross-cutting concepts](08-crosscutting-concepts.md) - Settings, logging, secrets, and exit codes.
* [Architecture decisions](09-architecture-decisions.md) - Why the contract lists every edge.
* [Quality requirements](10-quality-requirements.md) - The scenarios and the check for each.
* [Risks and technical debt](11-risks-and-technical-debt.md) - The gaps against the Go standards.
* [Glossary](12-glossary.md) - The terms the service uses.
