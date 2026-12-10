# Deploy agent

Run `tbhbdev-deploy agent CONFIG.json` on a machine with Docker Compose. The agent reads a signed lock every 30 seconds. It reconciles `db`, `api`, `workflows`, `events`, `frontend`, and `web` in that order. A failed check restores the service's previous image, or removes the service on its first deployment. The agent waits for a different lock before trying another rollout.

The configuration is a JSON object with these fields.

| Field | Value |
| --- | --- |
| `environment` | The environment name in the lock. |
| `key` | The base64-encoded Ed25519 public key. |
| `lock_url` | The URL serving the signed lock. |
| `listen` | The address and port for `GET /status`. |
| `compose` | A map from component names to local Compose files. Each file defines the service named for its component and uses `IMAGE` for its image reference. |
| `checks` | A map from component names to their HTTP version check URLs. A successful HTTP status passes the check. The `db` file defines a Compose service named `check`. |

A signed lock is a JSON object with `payload` and `signature` fields. Both are base64 encoded. The payload is the exact JSON byte sequence the key signs, with an `environment` string and an `images` map from component names to image references pinned by SHA-256 digest. Components absent from the lock are skipped.

`GET /status` returns a JSON object keyed by component. Each entry records the resulting `image` reference, when known, and the `check` outcome. The reported image points to the previous digest when rollback succeeds.

```sh
bazelisk test //factory/deploy/cmd/tbhbdev-deploy:tbhbdev-deploy_test
```
