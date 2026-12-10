# Events service architecture

The numbered pages describe the `factory/events` Go module. The [Structurizr workspace](workspace.dsl) defines the context, container, and component views.

* [Introduction and goals](01-introduction-and-goals.md) - Users and goals of the events service.
* [Constraints](02-constraints.md) - Build, dependency, and HTTP constraints.
* [Context and scope](03-context-and-scope.md) - Service boundaries and callers.
* [Solution strategy](04-solution-strategy.md) - Separation of process wiring, HTTP, and event policy.
* [Building block view](05-building-block-view.md) - Go packages and import relationships.
* [Runtime view](06-runtime-view.md) - Health, shutdown, and webhook sequences.
* [Deployment view](07-deployment-view.md) - Image, execution environment, and container checks.
* [Cross-cutting concepts](08-crosscutting-concepts.md) - Authentication, identity, and payload handling.
* [Architecture decisions](09-architecture-decisions.md) - Public envelope, health wiring, and the store boundary.
* [Quality requirements](10-quality-requirements.md) - Observable scenarios and their tests.
* [Risks and technical debt](11-risks-and-technical-debt.md) - Gaps in deployment and delivery coverage.
* [Glossary](12-glossary.md) - Event and service terminology.
