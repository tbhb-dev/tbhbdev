---
type: Architecture Overview
title: Solution strategy
description: How the module separates process lifecycle, transport, and event policy.
tags: [architecture, events]
status: stable
---

# 4. Solution strategy

Keep the command leaves small. The process entry point passes cancellation to the dispatcher, and the `serve` and `healthcheck` leaves delegate HTTP operations to the health server adapter.

Handle GitHub HTTP requests in a separate adapter. It checks the route and signature, then hands authenticated bytes to domain intake. Intake validates and normalizes the event and calls a supplied store for deliveries other than `ping`.

Put encoding, subjects, delivery keys, and body hashes in the public envelope package so Go callers use the same rules as intake. [Building block view](05-building-block-view.md)
