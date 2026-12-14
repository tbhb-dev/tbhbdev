# Deploy agent

Each `factory/deploy` release includes a `linux/amd64` build, `tbhbdev-deploy_linux_amd64`, and `tbhbdev-deploy_linux_amd64.sha256`. Install the agent from that asset and check it with `sha256sum --check`.

Start `tbhbdev-deploy agent CONFIG.json` on a machine with Docker Compose. The agent waits 30 seconds between lock requests. During rollout, it reconciles `db`, `api`, `workflows`, `events`, `frontend`, and `web` in that order. On a failed check, it removes the `db` migration container. For other services, it restores the previous image or removes the service if this was its first deployment. A different lock starts the next rollout.

The agent stores rollout results and rejected locks in the `CONFIG.json.rejected` directory beside the configuration file. It retries pending rollbacks before processing another lock and skips rejected locks after a restart. Keep that directory writable by the agent and preserve it across restarts.

Use a JSON object with these configuration fields.

| Field | Value |
| --- | --- |
| `environment` | Environment name from the lock. |
| `key` | Public Ed25519 key in Base64. |
| `lock_url` | Endpoint serving the signed lock. |
| `listen` | Address and port for `GET /v1/applied` and `GET /v1/receipts`. |
| `compose` | Component names and their local Compose files. Define a service with the component's name in each file and use `IMAGE` for its image reference. |
| `checks` | Component names and their HTTP version check URLs. An HTTP `2xx` response passes the check. For `db`, define a Compose service named `check` that depends on `db` with the `service_completed_successfully` condition. |

The agent rejects a lock that has a component with no `compose` entry, or, except for `db`, no `checks` entry, and the error says which component is missing it. Each environment's configuration lists every component that its lock contains. For the web components, point `frontend` at `ops/apps/bff-web/compose.yaml` and its check at `/api/v1/version` on the environment's `factory` name, and point `web` at `ops/apps/web/compose.yaml` and its check at `/version.json` on the same name. One `key` verifies the whole lock, so the web components don't take a key of their own.

Encode the lock's `payload` and `signature` as Base64 strings in a JSON object. Sign the exact bytes of the JSON payload. Inside the payload, `environment` names the environment and `images` maps component names to image references pinned with `@sha256:`. Optional payload fields set `rehearsal`, `attempt`, and per-component `rollouts` (`commits`, `purpose`, `intervention`, `incident`). During a rollout, the agent skips components absent from the lock.

`GET /v1/applied` returns each deployed component's `image` and `check` outcome. When rollback restores an image, the image reference contains the previous digest. For `prd` locks without `rehearsal: true`, the agent appends deterministic rollout receipts to `receipts.jsonl` in `CONFIG.json.rejected` and serves them on `GET /v1/receipts`.

## Promote

Run `tbhbdev-deploy promote CONFIG.json` on the machine that serves locks. It reads the newest release of each component once per two minutes, which keeps the releases-list requests under GitHub's limit of 60 unauthenticated requests per hour. It signs a `dqt` lock and writes it as `dqt.json` in `dir`. Point the `dqt` agent's `lock_url` at `http://LISTEN/dqt.json` and the `prd` agent's at `prd.json`. If a newest release has no `release-image.json` asset, promote refuses the release and doesn't write a lock until every release has one.

Each 30-second pass writes `prd.json` after `applied_url`, the `dqt` agent's `GET /v1/applied`, shows a `passed` check for every image in `dqt.json`. A `hold-prd` file in `dir` freezes `prd.json`, and a `hold-dqt` file freezes `dqt.json`. Delete the file to continue promoting.

| Field | Value |
| --- | --- |
| `key_file` | File holding the Base64 Ed25519 seed that signs locks. |
| `dir` | Directory for the lock files and `hold-prd`. |
| `listen` | Address and port serving `dir`. |
| `releases_url` | GitHub releases list of the repository, newest first, such as `.../releases?per_page=100`. |
| `applied_url` | `GET /v1/applied` of the `dqt` agent. |
| `components` | Component names and the release tag prefix of each, so `apps/api` matches `apps/api/v1.2.3`. |

## Break-glass

Run `tbhbdev-deploy break-glass CONFIG.json ENVIRONMENT COMPONENT IMAGE REASON` on the machine that serves locks, with the `promote` configuration. `ENVIRONMENT` is `dqt` or `prd`, `COMPONENT` is a key of `components`, and `IMAGE` ends in `@sha256:` and a digest.

The command signs a lock for that one component and creates `hold-ENVIRONMENT`, so promote stops replacing the lock. It appends the time, operator, environment, component, image and reason to `break-glass.jsonl` in `dir`, and it never requests the releases list. Delete the hold after the backport. The [runbook](../../docs/runbooks/break-glass-deploy.md) has the steps.

```sh
bazelisk test //factory/deploy/cmd/tbhbdev-deploy:tbhbdev-deploy_test
```
