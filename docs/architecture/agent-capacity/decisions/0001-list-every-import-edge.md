# 1. List every import edge

Date: 2026-12-11

## Status

Accepted

## Context

The earlier import contract let `cmd/agent-capacity` use every component and the telemetry vendors. The entry point grew into a second app layer, and nothing refused a new edge from it.

## Decision

Give each package its own component in `.go-arch-lint.yml`, with an explicit `mayDependOn` list and an explicit `canUse` list. Allow `cmd` the `cli` component and no vendor. Keep domain packages free of adapters and adapters free of `cli`.

## Consequences

A new edge needs a change to the contract, which a reviewer reads beside the code that needs it. The contract maps today's directories onto the layers, and a package that moves changes only its `in:` path.

[Import contract](../../../../factory/agent-capacity/.go-arch-lint.yml)
