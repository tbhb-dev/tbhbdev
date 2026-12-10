---
type: Architecture Overview
title: Introduction and goals
description: The purpose of the web app, its users, and what exists on main today.
tags: [architecture, web]
status: draft
---

# 1. Introduction and goals

## Overview

The web app is the planned browser view of the factory. A [contributor](workspace.dsl) opens it to read factory state without the command-line tool. Main has no web app code yet. These pages record the design and the pieces it builds on, and each page marks what exists.

## Goals

| Goal | Meaning |
| --- | --- |
| Show factory state | A contributor reads state from the factory API in a browser. |
| Reuse shared pieces | Sessions use `factory/auth`, the API contract comes from `factory/api`, and styling comes from `lib/design`. |
| Stay in the factory | The app belongs in `factory/` and depends on no product. |

## Quality goals

| Goal | Scenario |
| --- | --- |
| Safety | A request arrives with a session cookie that has a Domain attribute. The app rejects it. |
| Clarity | Each page lists the API endpoint it reads, so a reviewer can trace every screen to a contract. |

The [workspace](workspace.dsl) extends the [root workspace](../factory/workspace.dsl).
