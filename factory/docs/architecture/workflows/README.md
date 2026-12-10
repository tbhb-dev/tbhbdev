# Architecture of the workflows worker

The architecture of the worker in `factory/workflow-worker`, in the numbered sections of arc42. The views come from one Structurizr file named [workspace.dsl](workspace.dsl).

- [Introduction and goals](01-introduction-and-goals.md) - What the worker does today and the goals it serves.
- [Constraints](02-constraints.md) - The module, check, and runtime limits.
- [Context and scope](03-context-and-scope.md) - The systems around the worker.
- [Solution strategy](04-solution-strategy.md) - How the worker meets its goals.
- [Building block view](05-building-block-view.md) - The container and its components.
- [Runtime view](06-runtime-view.md) - Start, run, and stop.
- [Deployment view](07-deployment-view.md) - Where the worker runs, and the facts still unknown.
- [Cross-cutting concepts](08-crosscutting-concepts.md) - Logging, errors, and connection security.
- [Architecture decisions](09-architecture-decisions.md) - The decisions recorded so far.
- [Quality requirements](10-quality-requirements.md) - Scenarios and the tests that check them.
- [Risks and technical debt](11-risks-and-technical-debt.md) - The known gaps.
- [Glossary](12-glossary.md) - The Temporal terms used.
