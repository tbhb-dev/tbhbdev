---
type: Architecture Overview
title: Building block view
description: The building blocks of the web app and the edges between them.
tags: [architecture, web]
status: draft
---

# 5. Building block view

## Components

| Component | Role | Status |
| --- | --- | --- |
| Web app | The pages a contributor sees and the server that serves them. | Planned |
| Factory API | Serves the state the pages show. | Exists in `factory/api` with version and health endpoints |
| Session library | Seals and opens the `__Host-session` cookie through `factory/auth/session`. | Exists in `factory/auth` |
| Design tokens | Colors, type, and spacing from `lib/design`. | Exists in `lib/design` |

The `Components` view of the [workspace](workspace.dsl) shows the edges. The web app calls the factory API and seals sessions with the session library. It also styles pages with the design tokens. The split of the web app into a frontend and a server waits on the framework decision in section 9.
