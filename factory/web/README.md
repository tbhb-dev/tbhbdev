# Web

The version page shows its own release and the frontend backend and API versions. The web image serves the page and its `/version.json` on port 3000. Traefik sends same-origin requests under `/api/v1/` to the web frontend backend.

On load, the session cookie goes with a call to `GET /api/v1/me`. A 401 means no session, and a “Log in” link to `/auth/login/github` appears. Signed-in visitors see their GitHub login and a “Log out” form button that posts to `/auth/logout`. Logout restores the link. It stays plain HTML.
