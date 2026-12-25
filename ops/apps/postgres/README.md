# PostgreSQL stack

Compose stack and provisioning scripts for the shared PostgreSQL 19 image and
PgBouncer.

## Provisioning order and PgBouncer user list

Order matters. Run `./provision.sh` against the running `postgres` container
before starting `pgbouncer` for the first time:

1. Start `postgres` and wait until it accepts connections, then run
   `op run --env-file=provision.env -- ./provision.sh`.
2. After SQL provisioning succeeds, `provision.sh` writes or updates
   `pgbouncer_auth` in `.secrets/pgbouncer_userlist` (`0640`, group `70` when run
   with `pgbouncer` group privileges), keeping other entries intact.
3. Set `POSTGRES_OVERLAY_HOST` and run `docker compose --profile tailscale up -d`
   to start the full stack. To start a fresh project with Docker networking
   alone, run `COMPOSE_PROFILES= docker compose up -d`. If Compose starts before
   `provision.sh` creates `.secrets/pgbouncer_userlist`, Docker creates a directory
   at that path instead of mounting a file.

Because `provision.sh` atomically replaces `.secrets/pgbouncer_userlist`, Docker
bind-mounts keep pointing at the previous file until you recreate the
container. Recreate `pgbouncer` after re-running `provision.sh`:

```sh
docker compose up -d --force-recreate pgbouncer
```

## Apply and prove on the data host

Set `registry_cache_host` in inventory to the registry authority. For a manual
build and Compose run, set `REGISTRY_CACHE_HOST` in the shell environment.

`ansible/playbooks/postgres.yml` renders the environment and secret files and
starts Postgres. It pipes `provision.sql` into `psql` in the `postgres`
container to create any missing roles and databases before starting dependent
services. Passwords come from the vault references in `postgres_role_password_refs`
and reach `psql` on stdin alone.

Docker storage requires explicit volume keys. Use the keys in the existing
Compose declaration to keep the same volumes mounted. A stack with the
Postgres 19 volume keys uses these inventory settings.

```yaml
postgres_storage: docker
postgres_data_volume: postgres-data-19
postgres_log_volume: postgres-logs-19
```

For host storage, set `postgres_data_dir` and `postgres_log_dir` for the bind
mounts.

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
Set `postgres_tailscale_enabled: false` to use Docker networking alone. The role
skips the auth-key lookup and removes any existing sidecar container. To run
the Docker-network proof on its own, leave `postgres_service_host` unset.

To stop the stack while keeping its volumes, run
`docker compose --profile tailscale stop` in the project directory.

## Preloaded extensions

The server preloads `pg_textsearch` alone, and provisioning doesn't create the
extension `age`, the Apache Graph Extension (AGE). AGE 1.8.0 has a bug: after an
error in a transaction, the `ROLLBACK` can leak a lock. PostgreSQL then refuses
some connections with `failed to re-find shared lock object` until it restarts.
See [the issue](https://github.com/tbhb-dev/tbhbdev/issues/4342).

The image still installs AGE, because a backup of a database with the extension
doesn't restore without its files. A session that loads the library itself, with
`LOAD 'age'` or by calling one of its functions, can still cause the leak. Don't
do either on the shared server.

Upstream fixed the bug in
[commit `06ce678d`](https://github.com/apache/age/commit/06ce678d74210539705c77e2dc7c9fa861e2a331).
Once a release for PostgreSQL 19 has it, update the version in `Dockerfile` and
add `age` to `shared_preload_libraries` in `Dockerfile`, `compose.yaml` and
`backup/restore-drill.sh`. In the same change, create the extension in
`provision.sql` for each database that runs `TRUNCATE`. With AGE preloaded,
`TRUNCATE` fails in a database without the extension.

To deploy that change, first rename the image on the host, because the playbook
builds `shared-postgres:19` only when it's missing:

```sh
docker tag shared-postgres:19 shared-postgres:previous
docker image rm shared-postgres:19
```

Then run `postgres.yml`, and hold database migrations until it has finished.

## Backups

`pgbackrest.conf` configures the `main` stanza for write-ahead log archiving,
while host-specific repository credentials and cipher settings live under
`.secrets/pgbackrest/`. Archiving defaults to `off` (`POSTGRES_ARCHIVE_MODE`
in Compose, or `postgres_archive_mode` in the Ansible role). Set
`postgres_archive_mode: "on"` in the Ansible inventory (or
`POSTGRES_ARCHIVE_MODE=on` when running Compose standalone) after placing
repository settings in `.secrets/pgbackrest/` so failed archive pushes don't
hold onto write-ahead logs.
Each night, `backup/postgres-pgbackrest.timer` triggers
`backup/postgres-pgbackrest.service` to verify the stanza and run a full backup.

## Restore drill

Run `backup/restore-drill.sh` on the ops host with Docker and the local
`shared-postgres:19` image. Install `op`, `age`, and the Amazon Web Services (AWS)
command-line tool on the host. Set `POSTGRES_DUMP_BUCKET` and
`POSTGRES_DUMP_S3_ENDPOINT` from the dump job. Supply AWS credentials with
permission to list and read that bucket.

The 1Password account needs access to `op://backup/postgres-dump-key/private_key`.
The age private key there must match `POSTGRES_DUMP_AGE_RECIPIENT` in the dump
job. If the original key is unavailable, provision a replacement in the vault,
update the recipient, and run `postgres-dump.service` to produce a usable dump.

`COMPLETE` marks a finished upload. After installing `backup/postgres-dump.sh`
at `/usr/local/libexec/postgres-dump.sh`, start `postgres-dump.service` once to
publish a marked dump for the drill.

Before decryption, the drill compares the encrypted files in the newest marked
dump to their checksums in `SHA256SUMS`. A mismatch stops the drill. For a
verified dump, the script restores each database in an isolated container and
prints its row count. On exit it removes the temporary files, container, and
volume.
