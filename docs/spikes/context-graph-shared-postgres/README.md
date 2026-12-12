# Context graph on shared Postgres

## Question

Can the context graph read and write its own database on the shared Postgres image with its own login?

## Answer

Yes. On the shared Postgres 19 image, `graph_app` authenticated to `graph`, loaded and traversed an Apache Graph Extension (AGE) graph, and ran ranked text search. The graph can use the shared server once its setup grants access to the AGE catalog and to the graph objects.

Shared provisioning creates the database and logins, installs AGE and `pg_textsearch`, and sets the search path. In the scratch setup, the administrator granted `USAGE` on `ag_catalog` to `graph_owner` and `graph_app`. The owner created the graph and its labels, then granted the app schema usage, label table reads and inserts, and sequence usage. [Shared provisioning](../../../ops/apps/postgres/provision.sql)

## Scratch run

The run built the shared image from commit `4844b3d51` and started it with a fresh data volume. The image ID was `sha256:ca1519d278ebcf3ac1a70d575980a99ce22dd9f64df202f0797fa0cc32c66a55`. The server reported Postgres 19.0, AGE 1.8.0, and `pg_textsearch` 1.6.1. [Shared image definition](../../../ops/apps/postgres/Dockerfile)

| Check | Observed result |
| --- | --- |
| Owner creates a graph after shared provisioning | Postgres denied access to schema `ag_catalog`. |
| App loads the graph after the catalog grant | Postgres denied access to schema `spike`. |
| App repeats the load after the graph grants | The transaction committed two document vertices, an edge, and two searchable documents. |
| App reads from a new connection | The non-superuser session in `graph` returned the edge from document 1 to document 2. The search ranked document 1 first. |
| App connects to `factory` | Postgres denied the connection. |

The checkout has no context graph loader, so the run used synthetic documents and direct Postgres connections. The eventual loader and its connection through PgBouncer remain unverified.

Run the same fixture from the repository root. It starts and removes its own container and uses scratch credentials. [Verification script](verify.sh)

```bash
ops/apps/postgres/build.sh shared-postgres:graph-spike
bash docs/spikes/context-graph-shared-postgres/verify.sh
```
