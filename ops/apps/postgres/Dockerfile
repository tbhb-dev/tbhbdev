# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

FROM postgres:19@sha256:4ea94de574c17f0372722806c949757050fbb1cd7648410fe45d6bba275cc00e AS builder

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

RUN git clone --depth 1 --branch PG19/v1.8.0-rc0 https://github.com/apache/age.git /usr/src/age \
    && test "$(git -C /usr/src/age rev-parse HEAD)" = d03d1cb07aab5919bb6b6019863143d0e46db024 \
    && make -C /usr/src/age PG_CONFIG=/usr/bin/pg_config \
    && make -C /usr/src/age PG_CONFIG=/usr/bin/pg_config install DESTDIR=/staging

RUN git clone --depth 1 --branch v1.6.1 https://github.com/timescale/pg_textsearch.git /usr/src/pg_textsearch \
    && test "$(git -C /usr/src/pg_textsearch rev-parse HEAD)" = 857aa8e74cee744a7893a19d67281517011c64f8 \
    && make -C /usr/src/pg_textsearch PG_CONFIG=/usr/bin/pg_config \
    && make -C /usr/src/pg_textsearch PG_CONFIG=/usr/bin/pg_config install DESTDIR=/staging

FROM postgres:19@sha256:4ea94de574c17f0372722806c949757050fbb1cd7648410fe45d6bba275cc00e

ARG SOURCE_COMMIT=unknown
LABEL org.opencontainers.image.title="shared-postgres" \
      org.opencontainers.image.revision="${SOURCE_COMMIT}"

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        pgbackrest \
        postgresql-19-pgvector=1.0.0-1.pgdg13+1 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /staging/usr/ /usr/

RUN echo "shared_preload_libraries = 'age,pg_textsearch'" >> "/usr/share/postgresql/${PG_MAJOR}/postgresql.conf.sample" \
    && mkdir -p /var/log/pgbackrest /var/spool/pgbackrest /var/lib/pgbackrest /etc/pgbackrest \
    && chown -R 999:999 /var/log/pgbackrest /var/spool/pgbackrest /var/lib/pgbackrest /etc/pgbackrest

USER 999:999
