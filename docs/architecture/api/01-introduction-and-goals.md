---
type: Architecture Overview
title: 1. Introduction and goals
description: The API's callers and goals.
tags: [architecture, api]
status: stable
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# 1. Introduction and goals

The factory API gives callers a way to identify the running build and gives operators separate signals for process service liveness and service readiness for traffic.

| Stakeholder | Goal |
| --- | --- |
| HTTP clients | Read the binary version from a typed HTTP response. |
| Operators | Start the service, probe it, and drain active requests when it stops. |
| Maintainers | Keep routes and response types in sync with the contract. |

[Service README](../../../factory/api/README.md) · [OpenAPI contract](../../../factory/api/openapi/api.yaml)
