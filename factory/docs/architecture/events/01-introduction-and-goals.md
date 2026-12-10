---
type: Architecture Overview
title: Introduction and goals
description: Users, current capabilities, and goals of the events service.
tags: [architecture, events]
status: stable
---

# 1. Introduction and goals

The [events service](../../../events/README.md) provides a runnable Go process with health probes and graceful shutdown. Its module also defines a shared event envelope and a GitHub webhook handler that callers can exercise with a supplied store.

| Stakeholder | Goal |
| --- | --- |
| Operator | Start the process, identify its build, and distinguish liveness from readiness during shutdown. |
| Event consumer | Use a consistent event format, subject, and delivery key across Go callers. |
| Service maintainer | Exercise authentication and intake policy independently of deployment and storage. |
