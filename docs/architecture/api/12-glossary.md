---
type: Architecture Overview
title: 12. Glossary
description: The terms used in these pages.
tags: [architecture, api]
status: stable
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# 12. Glossary

| Term | Meaning |
| --- | --- |
| Binary version | The version string shared by `tbhbdev-api version` and `GET /v1/version`. |
| Service liveness | Whether the running process answers `GET /healthz`. |
| Service readiness | Whether the service can accept traffic. The operation for service readiness checks for an error on the request context. |
| OpenAPI contract | The YAML document that defines the HTTP operations and response types. |
| Generated router | The Go handler that binds paths to typed server operations and writes HTTP responses. |
