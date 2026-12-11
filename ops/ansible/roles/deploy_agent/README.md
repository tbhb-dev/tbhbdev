---
type: Readme
title: The deploy agent role
description: Render each environment's deploy agent configuration, Compose files and unit from the inventory.
tags: [ansible, deploy]
status: draft
---

This role writes `/var/lib/tbhbdev-deploy/config.json`, one Compose file per component under `/var/lib/tbhbdev-deploy/compose`, and the `tbhbdev-deploy.service` unit, then enables and starts the unit. Run `ansible/playbooks/deploy-agent.yml` against the `deploy_agent` inventory group, which holds the `dqt` and `prd` hosts.

The inventory lists every component its lock contains in `deploy_agent_components`. Each entry names `app`, the directory under `ops/apps` whose `compose.yaml` the role copies, and `check`, the HTTP version check URL. The `db` component has no check. The role refuses a component without an `app`, or, except for `db`, without a `check`. The next run replaces a hand edit of the files, and a second run with the same inventory leaves every file as it is. A new configuration or unit restarts the agent.

The role doesn't install the `tbhbdev-deploy` binary at `/usr/local/bin/tbhbdev-deploy`. Install a current build before the first run. Set `deploy_agent_run` to `false` to stage the files without starting the unit. Options are in `meta/argument_specs.yml`.
