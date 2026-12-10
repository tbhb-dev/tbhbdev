---
type: Decision Record
title: Keep the envelope public
description: Share the event encoding and identity rules through a public Go package.
tags: [architecture, events]
status: stable
decided: "2026-12-10"
---

# 1. Keep the envelope public

Date: 2026-12-10

## Status

Accepted

## Context

Intake and other Go modules need the same envelope encoding, event subject, delivery key, and body hash.

## Decision

Keep these rules in the public [envelope package](../../../../events/envelope/envelope.go), with only Go standard library dependencies.

## Consequences

Callers can use and test the event contract independently of the executable and its transport. Changes to the public format or naming rules affect every caller.
