---
type: Architecture Overview
title: 10. Quality requirements
description: The scenarios that exercise the contract and lifecycle.
tags: [architecture, api]
status: stable
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# 10. Quality requirements

| Quality | Scenario | Expected result |
| --- | --- | --- |
| Contract consistency | Regenerate the server from the current OpenAPI document. | The generated file matches the checked-in router. |
| Standalone operation | Start the HTTP handler without a database and call all three routes. | The version route returns the binary version and both probes return HTTP 200. |
| Service readiness | The typed operation for service readiness reports false. | The router answers HTTP 503. |
| Graceful shutdown | Cancel the service context with an active request. | The server allows that request to finish within its shutdown window. |

[Contract test](../../../factory/api/openapi/test_api.py) · [Generation check](../../../factory/api/internal/gen/BUILD.bazel) · [Router test](../../../factory/api/internal/gen/api_test.go) · [Listener tests](../../../factory/api/internal/adapters/httpin/httpin_internal_test.go)
