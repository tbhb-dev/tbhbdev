---
type: Readme
title: The deploy agent role
description: Render each environment's deploy agent configuration, Compose files and unit from the inventory.
tags: [ansible, deploy]
status: draft
---

This role writes `/var/lib/tbhbdev-deploy/config.json`, one Compose file per component under `/var/lib/tbhbdev-deploy/compose`, and the `tbhbdev-deploy.service` unit, then enables and starts the unit. Run `ansible/playbooks/deploy-agent.yml` against the `deploy_agent` inventory group, which holds the `dqt` and `prd` hosts.

Each inventory lists every component its lock contains in `deploy_agent_components`. An entry names `app`, the directory under `ops/apps` whose `compose.yaml` the role copies, and `check`, the HTTP version check URL. The `db` component has no check, and the role refuses any other component without one. The next run overwrites a hand edit of the files, and a second run with the same inventory leaves every file alone. A new configuration or unit restarts the agent.

Set `deploy_agent_secrets` to write files under `compose/.secrets`, which the Compose files read as `./.secrets/<name>`. A file takes its content, owner, group and mode from the entry, with root and mode 0400 as the defaults, and the task hides the content from its log. With an `api` component the role also writes `database_url`, the `factory_app` URL for the `factory` database through PgBouncer, owned by 65532 with mode 0400. The password comes from `deploy_agent_lookup_command` run on the controller with `deploy_agent_database_password_ref`, and the host and port come from `deploy_agent_database_address`, such as `pgbouncer:6432`. The role encodes the password for the URL. The role fails before writing anything when one of the three is missing. Secrets land before the agent starts.

Install a current `tbhbdev-deploy` binary at `/usr/local/bin/tbhbdev-deploy` before the first run, because the role doesn't install it. Set `deploy_agent_run` to `false` to stage the files without starting the unit. Options are in `meta/argument_specs.yml`.
