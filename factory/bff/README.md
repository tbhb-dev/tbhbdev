# Frontend backend contracts

The web contract defines `/api/v1/version` and documents a 401 response at `/api/v1/me`. The Apple contract defines the same version response under the iOS and macOS prefixes. Both contracts describe the frontend backend's build version and the upstream API build version.

`tbhbdev-bff-web` listens on port 8080 and reads the upstream API URL from `API_URL`. The release publishes an image, its digest manifest, and the Compose file. Set the promoter's `frontend` tag prefix to `factory/bff` and point the deploy agent's `frontend` entry at that Compose file. Compose joins the API and Traefik project networks. The version endpoint can serve as the deploy agent's HTTP check.
