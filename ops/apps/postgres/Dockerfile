# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

ARG POSTGRES_UPSTREAM=docker.io
FROM ${POSTGRES_UPSTREAM}/library/postgres:19@sha256:4ea94de574c17f0372722806c949757050fbb1cd7648410fe45d6bba275cc00e AS builder

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        bison \
        build-essential \
        ca-certificates \
        flex \
        git \
        pkg-config \
        postgresql-server-dev-19 \
    && rm -rf /var/lib/apt/lists/*

# The server doesn't load AGE. It's installed so that a backup with the extension
# restores. README.md says why.
RUN git clone --depth 1 --branch PG19/v1.8.0-rc0 https://github.com/apache/age.git /usr/src/age \
    && test "$(git -C /usr/src/age rev-parse HEAD)" = d03d1cb07aab5919bb6b6019863143d0e46db024 \
    && make -C /usr/src/age PG_CONFIG=/usr/bin/pg_config \
    && make -C /usr/src/age PG_CONFIG=/usr/bin/pg_config install DESTDIR=/staging

RUN git clone --depth 1 --branch v1.6.1 https://github.com/timescale/pg_textsearch.git /usr/src/pg_textsearch \
    && test "$(git -C /usr/src/pg_textsearch rev-parse HEAD)" = 857aa8e74cee744a7893a19d67281517011c64f8 \
    && make -C /usr/src/pg_textsearch PG_CONFIG=/usr/bin/pg_config \
    && make -C /usr/src/pg_textsearch PG_CONFIG=/usr/bin/pg_config install DESTDIR=/staging

FROM ${POSTGRES_UPSTREAM}/library/rust:1.96-trixie@sha256:1f0dbad1df66647807e6952d1db85d0b2bda7606cb2139d82517e4f009967376 AS rust

FROM ${POSTGRES_UPSTREAM}/library/postgres:19@sha256:4ea94de574c17f0372722806c949757050fbb1cd7648410fe45d6bba275cc00e AS vectorscale-builder

COPY --from=rust /usr/local/rustup /usr/local/rustup
COPY --from=rust /usr/local/cargo /usr/local/cargo
ENV RUSTUP_HOME=/usr/local/rustup \
    CARGO_HOME=/usr/local/cargo \
    PATH=/usr/local/cargo/bin:${PATH}

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        build-essential \
        ca-certificates \
        clang \
        git \
        libclang-dev \
        pkg-config \
        postgresql-server-dev-19 \
    && rm -rf /var/lib/apt/lists/*

# cargo-pgrx 0.19.5 requires rustc 1.96 or newer.
RUN cargo install --locked cargo-pgrx --version 0.19.5

# No release supports Postgres 19 yet: build the head of PR 287 at a pinned
# commit. A force push that moves the head fails the commit check.
RUN git init /usr/src/pgvectorscale \
    && git -C /usr/src/pgvectorscale remote add origin https://github.com/timescale/pgvectorscale.git \
    && git -C /usr/src/pgvectorscale fetch --depth 1 origin refs/pull/287/head \
    && git -C /usr/src/pgvectorscale checkout --quiet FETCH_HEAD \
    && test "$(git -C /usr/src/pgvectorscale rev-parse HEAD)" = 4791a678df8104e53c622c8833aefc8f0042948a

WORKDIR /usr/src/pgvectorscale/pgvectorscale
RUN cargo pgrx init --pg19 /usr/bin/pg_config \
    && cargo pgrx package --pg-config /usr/bin/pg_config --no-default-features \
        --features pg19,build_parallel --out-dir /out

FROM ${POSTGRES_UPSTREAM}/library/postgres:19@sha256:4ea94de574c17f0372722806c949757050fbb1cd7648410fe45d6bba275cc00e

ARG SOURCE_COMMIT=unknown
LABEL org.opencontainers.image.title="shared-postgres" \
      org.opencontainers.image.revision="${SOURCE_COMMIT}"

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        pgbackrest \
        postgresql-19-pgvector=1.0.0-1.pgdg13+1 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /staging/usr/ /usr/
COPY --from=vectorscale-builder /out/usr/ /usr/

RUN echo "shared_preload_libraries = 'pg_textsearch'" >> "/usr/share/postgresql/${PG_MAJOR}/postgresql.conf.sample" \
    && mkdir -p /var/log/pgbackrest /var/spool/pgbackrest /var/lib/pgbackrest /etc/pgbackrest \
    && chown -R 999:999 /var/log/pgbackrest /var/spool/pgbackrest /var/lib/pgbackrest /etc/pgbackrest

USER 999:999
