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
starts the Compose project. A final step pipes `provision.sql` into `psql` in
the `postgres` container, which creates the roles and databases on an empty
volume. Passwords come from the vault references in `postgres_role_password_refs`
and reach `psql` on stdin alone.

By default the role bind-mounts `postgres_data_dir` and `postgres_log_dir`. Set
`postgres_storage: docker` to keep data and logs in the named Docker volumes
`postgres-data` and `postgres-logs` instead: the role then needs no host
directory and hands the volumes to the image's `999:999` user before start-up.

`ansible/playbooks/postgres-proof.yml` checks the result. Success means
`pg_up 1` from the exporter and every client database in `pg_database`. A login
to each client database goes through PgBouncer, run with `psql` in the
`postgres` container. When you pass `postgres_service_host`, a second login
dials the `svc:postgres` service name from the controller, which needs `psql`.

The `ts` sidecar joins the tailnet on first start with a pre-authorized
`tag:postgres` auth key. The role writes it from `postgres_ts_authkey_ref` to
`.secrets/ts_authkey` (`0600`) with `no_log`, and Compose mounts that file and
sets `TS_AUTHKEY=file:/run/secrets/ts_authkey`. The key appears in no
Compose file, `.env`, `docker inspect` output or command line. `TS_AUTH_ONCE`
keeps a restart from using the key again once the node has joined.

To roll back, run `docker compose stop` in the project directory. Leave out
`-v` to keep the volumes.
