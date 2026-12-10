---
type: Architecture Overview
title: Architecture decisions
description: The decisions that fix the web app's shape, and the ones still open.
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
| The frontend framework and bundler | Any frontend code |
| The sign-in method | The runtime view's step 3 |
| The deployment host | Section 7 |

Record each decision as an architecture decision page here when it is made.
