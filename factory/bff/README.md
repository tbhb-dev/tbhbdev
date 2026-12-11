# Frontend backends

The web backend serves build versions at `/api/v1/version` and returns 401 at `/api/v1/me` until session handling is available. For iOS and macOS, the Apple contract defines the same version response under platform-specific prefixes.

## Run and deploy

Set `API_URL` to the factory API origin, then start `tbhbdev-bff-web` on port 8080. Use `/healthz` for liveness and `/readyz` to check upstream readiness.

The release includes the image digest manifest and the Compose file. Set the promoter's `frontend` tag prefix to `factory/bff`, point the agent's `frontend` entry at that Compose file, and use the same-origin `/api/v1/version` endpoint for the agent's rollout check.
