---
type: Readme
title: Event gateway deployment
description: Deploy the pinned event gateway and its outbound tunnel.
tags: [ansible, event-gateway]
status: draft
generated:
  - role: generated
    harness: codex:0.171.0
    model: openai:gpt-6.2-sol
    effort: medium
    surface: exec
    session: sha-256-64:a70c9a1a38534d54
    at: "2026-11-25T15:18:30Z"
---

The `ansible/playbooks/event-gateway.yml` playbook targets the `event_gateway` inventory group.
Set `event_gateway_deploy_commit` to a full monorepo commit and `event_gateway_deploy_session_bind` to the private IPv4 address for the session listener.
The role checks out that commit as `ops`. When its image tag is missing, `bazelisk` builds the image and the role loads it into Docker.
The deployment script uses the local Docker image ID and passes `--pull never`.

## Deployment prerequisites

Install `bazelisk`, Docker, and Compose. Allow `ops` to run Docker with `sudo`.
Pull the tunnel image pinned in `factory/event-gateway/deploy/compose.yaml` and provision the Cloudflare route.
Under the checkout's `factory/event-gateway/deploy/secrets/`, provision `github_webhook_secret`, `grafana_webhook_secret`, `event_gateway_session_tokens`, and `tunnel_token`.
Each must be a regular file owned by user ID 65532 with mode 0400.
The role checks for these four regular files under the configured checkout, `event_gateway_deploy_checkout`, in check mode too, and reports missing ones so the administrator can provision them before the next run.
Git ignores the secrets directory, so an in-place update of the checkout leaves the files as they are.

## Deploy a release tag

The example uses the gateway release `factory/event-gateway/v0.1.14`. Substitute the release you intend to deploy.
In a clone of the monorepo, fetch the tag and peel it to its full commit:

```sh
git fetch origin tag factory/event-gateway/v0.1.14
git rev-parse --verify 'refs/tags/factory/event-gateway/v0.1.14^{commit}'
```

For `v0.1.14` the result is `e65650c52aede5378524c5c1bd1a9a5abf446c95`. Pass the full commit as `event_gateway_deploy_commit`, because the role accepts only a 40-hex commit and not a tag name.

Before the first run, record the commit the host runs now so you can roll back. On the target host, run `sudo -u ops git -C /home/ops/event-gateway-deploy/repo rev-parse HEAD`, or use your `event_gateway_deploy_checkout` path.

Run the playbook with `--check` first, then without it. Leave the existing checkout in place for both runs.
Both runs check the four secret files under that checkout, and only that checkout holds the secrets. Moving the checkout aside fails the check, and the apply would clone a checkout without the secrets.
Check mode keeps the checkout at its current commit. It stops after the secret check and leaves the containers alone. The apply updates the checkout in place to the commit you passed.
After the apply, the role waits until both containers report healthy. Confirm the session listener answers on port 8081 at the `event_gateway_deploy_session_bind` address.

## Rollback

To roll back, set `event_gateway_deploy_commit` to the pre-deploy commit you recorded and apply the playbook again through this role, with `--check` first.
The role updates the same checkout in place and leaves the secret files at the path it checks. Then confirm the session listener on port 8081 as in the deploy steps.
