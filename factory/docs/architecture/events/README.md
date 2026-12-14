# Events service architecture

The numbered pages follow arc42 and describe the health server, the GitHub intake code, and the work needed to connect them.

| Section | Page |
| --- | --- |
| 1 | [Introduction and goals](01-introduction-and-goals.md) |
| 2 | [Constraints](02-constraints.md) |
| 3 | [Context and scope](03-context-and-scope.md) |
| 4 | [Solution strategy](04-solution-strategy.md) |
| 5 | [Building block view](05-building-block-view.md) |
| 6 | [Runtime view](06-runtime-view.md) |
| 7 | [Deployment view](07-deployment-view.md) |
| 8 | [Cross-cutting concepts](08-crosscutting-concepts.md) |
| 9 | [Architecture decisions](09-architecture-decisions.md) |
| 10 | [Quality requirements](10-quality-requirements.md) |
| 11 | [Risks and technical debt](11-risks-and-technical-debt.md) |
| 12 | [Glossary](12-glossary.md) |

The Structurizr model extends the shared factory workspace. Use the following command to render its context, container, and component views. Bazel prints the export directory, which contains the SVG and PNG diagrams.

```sh
bazelisk build //factory/docs/architecture/events:architecture.renders
```

[Events workspace](workspace.dsl) · [Factory workspace](../../../../docs/architecture/factory/workspace.dsl)
