---
type: Architecture Overview
title: Risks and technical debt
description: What is unknown or missing in the web app design.
tags: [architecture, web]
status: draft
---

# 11. Risks and technical debt

## Risks

| Risk | Effect | Owner |
| --- | --- | --- |
| The factory API has only version and health endpoints. | A page has no state to show until endpoints exist. | Owners of `factory/api` |
| No frontend toolchain is chosen. | The first page can't build under Bazel. | Owners of `factory/` |
| The deployment host is not named. | The cookie rules can't be checked against a real origin. | Owners of `factory/` |

## Debt

None yet, because no code exists. The docs themselves are a design: each page that says "planned" needs an update when its code lands.
