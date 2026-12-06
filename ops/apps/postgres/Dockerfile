# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

FROM postgres:17@sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9 AS builder

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        bison \
        build-essential \
        ca-certificates \
        flex \
        git \
        pkg-config \
        postgresql-server-dev-17 \
    && rm -rf /var/lib/apt/lists/*

RUN git clone --depth 1 --branch PG17/v1.7.0-rc0 https://github.com/apache/age.git /usr/src/age \
    && make -C /usr/src/age PG_CONFIG=/usr/bin/pg_config \
    && make -C /usr/src/age PG_CONFIG=/usr/bin/pg_config install DESTDIR=/staging

RUN git clone --depth 1 --branch v1.6.1 https://github.com/timescale/pg_textsearch.git /usr/src/pg_textsearch \
    && make -C /usr/src/pg_textsearch PG_CONFIG=/usr/bin/pg_config \
    && make -C /usr/src/pg_textsearch PG_CONFIG=/usr/bin/pg_config install DESTDIR=/staging

FROM postgres:17@sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9

ARG SOURCE_COMMIT=unknown
LABEL org.opencontainers.image.title="shared-postgres" \
      org.opencontainers.image.revision="${SOURCE_COMMIT}"

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        pgbackrest \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /staging/usr/ /usr/

RUN echo "shared_preload_libraries = 'age,pg_textsearch'" >> "$(pg_config --sharedir)/postgresql.conf.sample" \
    && mkdir -p /var/log/pgbackrest /var/spool/pgbackrest /var/lib/pgbackrest /etc/pgbackrest \
    && chown -R 999:999 /var/log/pgbackrest /var/spool/pgbackrest /var/lib/pgbackrest /etc/pgbackrest

USER 999:999
