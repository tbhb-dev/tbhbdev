---
type: Readme
title: The deploy agent role
description: Render each environment's deploy agent configuration, Compose files and unit from the inventory.
tags: [ansible, deploy]
status: draft
---

This role writes `/var/lib/tbhbdev-deploy/config.json`, one Compose file per component under `/var/lib/tbhbdev-deploy/compose`, and the `tbhbdev-deploy.service` unit, then enables and starts the unit. Run `ansible/playbooks/deploy-agent.yml` against the `deploy_agent` inventory group, which holds the `dqt` and `prd` hosts.

Each inventory lists every component its lock contains in `deploy_agent_components`. Set `app` to the directory under `ops/apps` whose `compose.yaml` the role copies. Set `check` to the HTTP version check URL. For `bff-ios`, the default URL is `http://127.0.0.1:18084/bff/ios/v1/version`. For `bff-macos`, the default URL is `http://127.0.0.1:18083/bff/macos/v1/version`. Omit `check` for `db`. Rerunning the role overwrites hand edits and preserves files that match the inventory. A new configuration or unit restarts the agent.

Set `deploy_agent_secrets` to write files under `compose/.secrets`, which the Compose files read as `./.secrets/<name>`. A file takes its content, owner, group and mode from the entry, with root and mode 0400 as the defaults, and the task hides the content from its log. With an `api` or `db` component the role also writes `database_url`, the `factory_app` URL for the `factory` database through PgBouncer, owned by 65532 with mode 0400. `deploy_agent_lookup_command` runs on the controller with `deploy_agent_database_password_ref` to fetch the password, which the role URL-encodes. `deploy_agent_database_address` holds the host and port, as in `pgbouncer:6432`. A missing input fails the run before the role writes anything. Secrets land before the agent starts.

The role installs `/usr/local/bin/tbhbdev-deploy` from the `tbhbdev-deploy_linux_amd64` asset of the `factory/deploy` release named by `deploy_agent_version`, and checks it against `deploy_agent_sha256`. To install a new agent release, change both values to the new release's version and the hash in its `.sha256` asset. A changed binary restarts the agent unit and no other. Set `deploy_agent_run` to `false` to stage the files without starting the unit. Options are in `meta/argument_specs.yml`.

With a `bff-web` component, set `deploy_agent_web_origin` (the HTTPS origin of the web name) and `deploy_agent_github_client_id`. The unit passes them to Compose as `WEB_ORIGIN` and `GITHUB_CLIENT_ID`, and a missing one fails the run before the role writes anything.

With a `workflows` component, set `deploy_agent_workflows_temporal_address` to the Temporal frontend address. Use the DNS name from the server certificate. In `deploy_agent_secrets`, put the trust bundle in `workflows_temporal_ca`. Store the client certificate and key in `workflows_temporal_cert` and `workflows_temporal_key`. Use Privacy-Enhanced Mail (PEM) format for all three files, with owner `65532` and the default mode `0400`. The version check defaults to `http://127.0.0.1:8080/version`.

The agent pulls the images named in the signed deploy lock. Factory releases use public images from `ghcr.io/tbhb-dev`. If a registry requires credentials, set `deploy_agent_registry`, `deploy_agent_registry_username`, `deploy_agent_registry_password_ref`, and `deploy_agent_lookup_command`. The role writes Docker pull credentials to `/var/lib/tbhbdev-deploy/.docker/config.json` (mode `0600`, hidden from logs) and passes `DOCKER_CONFIG=/var/lib/tbhbdev-deploy/.docker` to the unit.
