# Frontend backends

The web backend serves build versions at `/api/v1/version` and signs users in with GitHub at `/auth/login/github`, `/auth/callback/github` and `POST /auth/logout`, which set and clear the sealed `__Host-session` cookie. `/api/v1/me` returns 401 until the session check on `/api/v1` lands. For iOS and macOS, the Apple contract defines the same version response under platform-specific prefixes.

## Run and deploy

Set `API_URL` to the factory API origin. To turn sign-in on, set all of `WEB_ORIGIN` to the HTTPS origin of the web name, `GITHUB_CLIENT_ID` to the GitHub App client ID, `SESSION_KEYS_FILE` to a file of `id:hex` lines and `API_TOKEN_FILE` to the API service token file, then start `tbhbdev-bff-web` on port 8080. With none of the four, the backend starts without sign-in and answers 404 on `/auth`. With only some, it refuses to start and names each missing one. The Compose file takes `WEB_ORIGIN` and `GITHUB_CLIENT_ID` from the deploy environment and mounts the `session_keys` and `api_token` files from `BFF_SESSION_KEYS_FILE` and `BFF_API_TOKEN_FILE`, which stay unset to leave sign-in off. The files are owned by the container user, 65532. Use `/healthz` for liveness and `/readyz` to check upstream readiness.

The release includes the image digest manifest and the Compose file. Set the promoter's `frontend` tag prefix to `factory/bff`, point the agent's `frontend` entry at that Compose file, and use the same-origin `/api/v1/version` endpoint for the agent's rollout check.
