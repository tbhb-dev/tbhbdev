---
type: Architecture Overview
title: Risks and technical debt
description: The unknowns and gaps in the web app design.
tags: [architecture, web]
status: draft
---

# 11. Risks and technical debt

## Risks

| Risk | Effect | Owner |
| --- | --- | --- |
| The factory API has only version and health endpoints. | A page has no state to show until endpoints exist. | Maintainers of `factory/api` |
| Nobody has chosen a frontend toolchain. | The first page can't build under Bazel. | Maintainers of `factory/` |
| Nobody has named a deployment host. | A real origin can't confirm the cookie rules. | Maintainers of `factory/` |

## Debt

The web app has no code, so it has no code debt. These pages describe a design. Update each page marked planned when its code merges.
