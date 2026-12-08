# PostgreSQL stack

Compose stack and provisioning scripts for the shared PostgreSQL 17 instance and
PgBouncer.

## Provisioning order and PgBouncer user list

Run `./provision.sh` against the running `postgres` container before starting
`pgbouncer` for the first time:

1. Start `postgres` and wait until it accepts connections, then run
   `op run --env-file=provision.env -- ./provision.sh`.
2. After SQL provisioning succeeds, `provision.sh` writes or updates the
   `pgbouncer_auth` entry in `.secrets/pgbouncer_userlist` (`0640`, group `70`
   when run with `pgbouncer` group privileges) while preserving other entries.
3. Start the full stack with `docker compose up -d`. Running Compose before
   `provision.sh` creates `.secrets/pgbouncer_userlist` causes Docker to create
   a directory at that path instead of mounting a file.

Because `provision.sh` atomically replaces `.secrets/pgbouncer_userlist` and
Docker bind-mounts the original file, recreate `pgbouncer` after re-running
`provision.sh` so the container sees the updated file:

```sh
docker compose up -d --force-recreate pgbouncer
```
