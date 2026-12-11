---
type: Readme
title: The deploy agent role
description: Render each environment's deploy agent configuration, Compose files and unit from the inventory.
tags: [ansible, deploy]
status: draft
---

This role writes `/var/lib/tbhbdev-deploy/config.json`, one Compose file per component under `/var/lib/tbhbdev-deploy/compose`, and the `tbhbdev-deploy.service` unit, then enables and starts the unit. Run `ansible/playbooks/deploy-agent.yml` against the `deploy_agent` inventory group, which holds the `dqt` and `prd` hosts.

Each inventory lists every component its lock contains in `deploy_agent_components`. An entry names `app`, the directory under `ops/apps` whose `compose.yaml` the role copies, and `check`, the HTTP version check URL. The `db` component has no check, and the role refuses any other component without one. A hand edit of the files gets replaced on the next run, and a second run with the same inventory leaves every file alone. A new configuration or unit restarts the agent.

Install a current `tbhbdev-deploy` binary at `/usr/local/bin/tbhbdev-deploy` before the first run, because the role doesn't install it. Set `deploy_agent_run` to `false` to stage the files without starting the unit. Options are in `meta/argument_specs.yml`.
