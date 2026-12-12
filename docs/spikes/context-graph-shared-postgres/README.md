# Context graph on shared Postgres

## Question

Can the context graph read and write its own database on the shared Postgres image with its own login?

## Answer

Yes. The shared Postgres 19 image handled a graph load and ranked text search as `graph_app` in `graph`.

Shared provisioning installs Apache Graph Extension (AGE) and `pg_textsearch` in `graph`. Before it can create labels, `graph_owner` needs usage on `ag_catalog`. The app needs the same catalog access, plus usage on the graph schema and its sequences and permission to read and insert rows in the label tables. [Shared provisioning](../../../ops/apps/postgres/provision.sql)

## Scratch run

The scratch run built the shared image from commit `4844b3d51` and started it with a fresh data volume. Its image ID was `sha256:ca1519d278ebcf3ac1a70d575980a99ce22dd9f64df202f0797fa0cc32c66a55`. Postgres reported version 19.0 with AGE 1.8.0 and `pg_textsearch` 1.6.1. [Shared image definition](../../../ops/apps/postgres/Dockerfile)

## Results

| Check | Observed result |
| --- | --- |
| Owner creates a graph after shared provisioning | Postgres denied access to schema `ag_catalog`. |
| App loads the graph after the catalog grant | Postgres denied access to schema `spike`. |
| App repeats the load after the graph grants | The transaction committed two document vertices, an edge, and two searchable documents. |
| App reads from a new connection | The non-superuser session in `graph` returned the edge from document 1 to document 2. The search ranked document 1 first. |
| App connects to `factory` | Postgres denied the connection. |

This run used synthetic documents and direct Postgres connections. The graph loader and its path through PgBouncer remain unverified.

## Reproduce

Run the same fixture from the repository root. It starts and removes its own container and uses scratch credentials. [Verification script](verify.sh)

```bash
ops/apps/postgres/build.sh shared-postgres:graph-spike
bash docs/spikes/context-graph-shared-postgres/verify.sh
```
