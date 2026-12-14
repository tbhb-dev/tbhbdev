---
type: Decision Record
title: 1. Generate HTTP bindings from OpenAPI
description: Use the API contract as the source for generated HTTP bindings.
tags: [architecture, api]
status: stable
decided: "2026-12-10"
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# 1. Generate HTTP bindings from OpenAPI

Date: 2026-12-10

## Status

Accepted

## Context

The API needs the same paths and response shapes in the server and its clients.

## Decision

Define the endpoints in OpenAPI. Generate a Go router and a typed server interface from the contract. Put the server operations in the HTTP adapter. Generate Go client bindings from the same document.

## Consequences

After a contract change, regenerate the bindings and update the affected callers. Bazel tests that the new server bindings match the checked-in file.

[OpenAPI contract](../../../../factory/api/openapi/api.yaml) · [Server generation check](../../../../factory/api/internal/gen/BUILD.bazel) · [Client generation](../../../../factory/api-clients/go/BUILD.bazel)
