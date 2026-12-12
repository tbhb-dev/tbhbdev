# Web

The version page shows its own release and the frontend backend and API versions. The web image serves the page and its `/version.json` on port 3000. Traefik sends same-origin requests under `/api/v1/` to the web frontend backend.

The page also shows the signed-in user. It calls `GET /api/v1/me` with the session cookie on load. A 200 shows the `login` and a Log out form that posts to `/auth/logout`. Any other answer shows a Log in link to `/auth/login/github`.
