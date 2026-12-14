# Frontend backends

The web backend serves build versions at `/api/v1/version` and signs users in with GitHub at `/auth/login/github`, `/auth/callback/github` and `POST /auth/logout`, which set and clear the sealed `__Host-session` cookie. `/api/v1/me` returns the signed-in user when the sealed `__Host-session` cookie is valid, or 401 otherwise. For iOS and macOS, the Apple contract defines the same version response under platform-specific prefixes. `tbhbdev-bff-ios` serves `/bff/ios/v1/version`, `/healthz` and `/readyz` on port 8080 using `API_URL`, and `ops/apps/bff-ios/compose.yaml` publishes port 18084 on loopback for deploy checks.

## Run and deploy

Set `API_URL` to the factory API origin, then start `tbhbdev-bff-web` on port 8080. Sign-in needs four more settings: `WEB_ORIGIN` (the HTTPS origin of the web name), `GITHUB_CLIENT_ID` (the GitHub App client ID), `SESSION_KEYS_FILE` (a file of `id:hex` lines) and `API_TOKEN_FILE` (the API service token file). Without any of them the backend starts with sign-in off and answers 404 on `/auth`. With only some of them, the backend refuses to start and lists the missing ones. The Compose file takes `WEB_ORIGIN` and `GITHUB_CLIENT_ID` from the deploy environment and mounts the `session_keys` and `api_token` files from `BFF_SESSION_KEYS_FILE` and `BFF_API_TOKEN_FILE`. Leave those two unset to keep sign-in off. The container user, 65532, must own the files. Use `/healthz` for liveness and `/readyz` to check upstream readiness.

The release includes the image digest manifest and the Compose file. Set the promoter's `frontend` tag prefix to `factory/bff`, point the agent's `frontend` entry at that Compose file, and use the same-origin `/api/v1/version` endpoint for the agent's rollout check.

For iOS, set the promoter's `bff-ios` tag prefix to `factory/bff-ios`. After starting the service, the agent checks `http://127.0.0.1:18084/bff/ios/v1/version` by default.

For macOS, `tbhbdev-bff-macos` takes `API_URL` and serves `/healthz`, `/readyz`, and `/bff/macos/v1/version` on port 8080. Before it uploads `release-image.json`, the `factory/bff-macos` release starts the image by digest and checks the endpoint's `version` against the release version.

Configure the promoter with `factory/bff-macos` as the `bff-macos` tag prefix. Set the `bff-macos` component's `app` to `bff-macos` in the deploy agent inventory. The role installs `ops/apps/bff-macos/compose.yaml` and defaults the check URL to `http://127.0.0.1:18083/bff/macos/v1/version`. After Compose starts the new image, the agent calls that URL.
