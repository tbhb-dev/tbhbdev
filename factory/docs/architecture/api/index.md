<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Factory API architecture

* [1. Introduction and goals](01-introduction-and-goals.md) - The API's callers and goals.
* [2. Constraints](02-constraints.md) - Rules for the contract, Go imports, and startup.
* [3. Context and scope](03-context-and-scope.md) - The service boundary and interfaces.
* [4. Solution strategy](04-solution-strategy.md) - The design of the generated routes and HTTP adapter.
* [5. Building block view](05-building-block-view.md) - The binary and its source packages.
* [6. Runtime view](06-runtime-view.md) - Startup, requests, probes, and shutdown.
* [7. Deployment view](07-deployment-view.md) - The image, runtime settings, and listener.
* [8. Crosscutting concepts](08-crosscutting-concepts.md) - Configuration, output, and HTTP limits.
* [9. Architecture decisions](09-architecture-decisions.md) - The choices behind the routes and server lifecycle.
* [10. Quality requirements](10-quality-requirements.md) - The scenarios that exercise the contract and lifecycle.
* [11. Risks and technical debt](11-risks-and-technical-debt.md) - The proxy integration gap.
* [12. Glossary](12-glossary.md) - The terms used in these pages.

## Diagrams

The [Structurizr workspace](workspace.dsl) extends the [factory workspace](../../../../docs/architecture/factory/workspace.dsl). Build the context, container, and component views with `bazelisk build //factory/docs/architecture/api:workspace.renders`. The generated SVGs are in the target's `diagrams` output directory.
