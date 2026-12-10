# 1. The web app is a separate service

Date: 2026-12-10

## Status

Accepted

## Context

The API contract serves machines and changes on its own schedule. A page change must not take the API down.

## Decision

The web app runs as its own service and reads data through the API. It opens no database connection.

## Consequences

The API stays the one place that checks access to data. Each page costs one extra hop, and the deployment has one more container.
