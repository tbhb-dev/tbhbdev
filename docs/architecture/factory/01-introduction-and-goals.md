---
type: Architecture Overview
title: Introduction and goals
description: The scope of the factory architecture and its shared workspace.
tags: [architecture]
status: stable
---

# 1. Introduction and goals

Internal tools and services in `factory/` help contributors build and check changes. Products use shared libraries in `lib/`. Factory projects can't depend on products.

The [root workspace](workspace.dsl) defines the contributor role for subsystem diagrams. In its [own workspace](../../../factory/docs/architecture/cli/workspace.dsl), the command-line tool extends that model with its components and relationships.
