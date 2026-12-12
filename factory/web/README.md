# Web

The version page shows its own release and the frontend backend and API versions. The web image serves the page and its `/version.json` on port 3000. Traefik sends same-origin requests under `/api/v1/` to the web frontend backend.

On load, the page also calls `GET /api/v1/me` with the session cookie. A 200 shows the `login` and a Log out form that posts to `/auth/logout`, and any other answer shows a Log in link to `/auth/login/github`.
