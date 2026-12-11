# Web

The version page shows its own release and the frontend backend and API versions. The web image serves the page and its `/version.json` on port 3000. Traefik forwards `/bff/web/v1/version` on the same origin to `frontend:8080`. Deploy that backend on the shared Compose network to show the frontend backend and API versions.
