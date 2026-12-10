---
type: Architecture Overview
title: Architecture decisions
description: The decisions that fix the design of the web app, and the open ones.
tags: [architecture, web]
status: draft
---

# 9. Architecture decisions

## Decided

| Decision | Reason |
| --- | --- |
| The web app is a factory project. | It serves contributors and no product depends on it. |
| Sessions use `factory/auth`. | The package already defines the sealed host-only cookie. |

## Open

| Decision | Blocks |
| --- | --- |
| The frontend framework and bundler | All frontend code |
| The sign-in method | Step 3 of the runtime view |
| The deployment host | Section 7 |

Record each decision as a page in this directory when someone makes it.
