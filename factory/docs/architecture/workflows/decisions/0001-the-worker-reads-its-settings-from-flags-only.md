# 1. The worker reads its settings from flags only

Date: 2026-12-10

## Status

Accepted

## Context

The worker needs the Temporal address, namespace, task queue, and optional TLS files. It runs as one binary with no configuration file in the repository.

## Decision

The worker reads these settings from command-line flags and from the certificate files that the TLS flags name. It reads no environment variable and no configuration file.

## Consequences

A deployment states every setting in its command line. The usage line lists all flags, and the tests cover each of them. A deployment that needs secrets in the environment has to expand them into flags.
