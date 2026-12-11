# Web

The version page shows its own release and the frontend backend and API versions. The web image serves the page and its `/version.json` on port 3000. Traefik sends same-origin requests under `/api/v1/` to the web frontend backend.
