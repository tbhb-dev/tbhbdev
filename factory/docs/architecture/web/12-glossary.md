---
type: Architecture Overview
title: Glossary
description: The terms the web app pages use.
tags: [architecture, web]
status: draft
---

# 12. Glossary

| Term | Meaning |
| --- | --- |
| Web app | The planned browser view of the factory. |
| Factory API | The HTTP service defined by `factory/api/openapi/api.yaml`. |
| Session cookie | The `__Host-session` cookie that `factory/auth/session` builds. It has `Secure`, `HttpOnly`, `SameSite=Lax`, and an empty Domain. |
| Design tokens | The shared color, type, and spacing values in `lib/design`. |
