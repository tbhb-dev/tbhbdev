# PostgreSQL stack

Compose stack and provisioning scripts for the shared PostgreSQL 17 instance and
PgBouncer.

## Provisioning order and PgBouncer user list

Order matters. Run `./provision.sh` against the running `postgres` container
before starting `pgbouncer` for the first time:

1. Start `postgres` and wait until it accepts connections, then run
   `op run --env-file=provision.env -- ./provision.sh`.
2. After SQL provisioning succeeds, `provision.sh` writes or updates
   `pgbouncer_auth` in `.secrets/pgbouncer_userlist` (`0640`, group `70` when run
   with `pgbouncer` group privileges), keeping other entries intact.
3. Start the full stack with `docker compose up -d`. If Compose starts before
   `provision.sh` creates `.secrets/pgbouncer_userlist`, Docker creates a
   directory at that path instead of mounting a file.

Because `provision.sh` atomically replaces `.secrets/pgbouncer_userlist`, Docker
bind-mounts keep pointing at the previous file until you recreate the
container. Recreate `pgbouncer` after re-running `provision.sh`:

```sh
docker compose up -d --force-recreate pgbouncer
```

## Apply and prove on the data host

`ansible/playbooks/postgres.yml` renders the environment and secret files and
starts the Compose project. It then pipes `provision.sql` into `psql` in the
`postgres` container, so the first run on an empty volume creates the roles and
databases. The passwords come from the vault references in
`postgres_role_password_refs` and reach `psql` on stdin alone.

Then run `ansible/playbooks/postgres-proof.yml`. It needs `pg_up 1` from the
exporter and every client database in `pg_database`. It also logs in to each
client database through PgBouncer on the tailnet name, so the controller needs
`psql`.

To roll back, run `docker compose stop` in the project directory and keep the
volumes by leaving out `-v`.
