---
description: The user configuration file and deployment settings.
generated:
  - role: generated
    harness: codex:0.171.0
    model: openai:gpt-6.2-sol
    effort: high
    surface: exec
    session: sha-256-64:5791e98cf8338ef1
    at: "2026-12-07T13:33:40Z"
status: stable
tags: [config]
title: Config
type: Reference
---

# Config

The values of one deployment come from the user config at `$XDG_CONFIG_HOME/tbhbdev/config.toml`, where `XDG_CONFIG_HOME` defaults to `.config` in the home directory. The package has no defaults for them, and no environment variable or plugin overrides them. When the file or a required key is missing, the command fails, and its error gives the file's path and the `[table] key`. Optional settings include the `[agent]` and `[gh_budget]` tables. Commands read the file when they first need a value. `--help` works without the file.

```toml
[op]
account = "example.1password.com"

[connect]
endpoints = ["https://connect.example.com"]

[admin]
vault = "vault-admin"
item = "item-admin"
protected_repositories = ["tbhb-dev/gadget"]

[gh_budget]
hourly_limit = 300
core_floor = 1000
```

`tbhbdev admin` reads `[admin] vault` and `[admin] item` unless you supply the corresponding flags. The package has no defaults for these two settings. The optional `[admin] protected_repositories` list names additional `OWNER/REPO` repositories that archive calls cannot archive.

`[gh_budget]` sets the agent `gh` budget that [GitHub polling](agent/github-polling.md) describes. Its values are whole numbers, and the ones shown are the defaults.

The operator's host tooling outside this repository installs the config on each agent host. See [Agent hosts](agent-hosts.md) for the host requirements.
