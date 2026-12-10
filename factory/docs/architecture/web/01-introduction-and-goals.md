---
type: Architecture Overview
title: Introduction and goals
description: What the web app is for, who uses it, and what exists on main today.
tags: [architecture, web]
status: draft
---

# 1. Introduction and goals

## Overview

The web app is the planned browser view of the factory. A [contributor](workspace.dsl) opens it to see factory state without running the command-line tool. No web app code exists on main. This section set records the design and the pieces it builds on, and each page says which parts exist.

## Goals

| Goal | Meaning |
| --- | --- |
| Show factory state | A contributor reads state from the factory API in a browser. |
| Reuse the shared pieces | Sessions use `factory/auth`, the API contract comes from `factory/api`, and styling comes from `lib/design`. |
| Stay inside the factory | The app lives under `factory/` and depends on no product. |

## Quality goals

| Goal | Scenario |
| --- | --- |
| Safety | A request arrives with a session cookie that has a Domain attribute. The app refuses it. |
| Clarity | A page names the API endpoint it reads, so a reviewer can trace each screen to a contract. |

The [workspace](workspace.dsl) extends the [root workspace](../factory/workspace.dsl).
