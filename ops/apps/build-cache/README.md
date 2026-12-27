---
type: Readme
title: Bazel remote cache on the storage host
description: The Compose project that serves the Bazel remote cache from the primary storage host, who may use it, and how it starts after a reboot.
tags: [bazel, cache, docker, s3]
status: draft
---

# Bazel remote cache on the storage host

The `build-cache` Compose project runs [`factory/cache-server`](../../../factory/cache-server) on the primary storage host. It answers with the request handler in [`factory/bazel-r2-cache`](../../../factory/bazel-r2-cache/README.md).

## Who reaches it

The network policy lets build hosts, lab hosts, and CI's jobs connect to TCP port 8480 on the host's `Tailscale` address, and the operator's own devices can connect too. It blocks everyone else. A job on GitHub's runners joins the private network first, with a key for the cache alone.

`CACHE_BIND_ADDR` in `compose.env` has to be the `Tailscale` address. The server speaks plain HTTP, and clients send their token in a header. `WireGuard` encrypts that traffic, and no other network on the host does.

## Who writes what

Main's token writes `ac/main`, and a pull request's token writes the entries of that pull request. A host's token can read and can't write. The server hashes each uploaded blob and refuses one that doesn't match its digest.

## One instance and its store

One container runs four processes on a local disk. In the background, the server copies each blob to a bucket in the S3 store on the same host. It reads from the bucket when the disk lacks a blob. Action results stay on the disk alone, so a deleted one can't come back from the bucket.

## Expiry and size

A blob goes 21 days after its last use. The server counts an action result's 7 or 14 days from its upload. In the bucket, a lifecycle rule deletes each object 21 days after its upload.

Both stores share one volume. If less than 2 TiB is free there, the server refuses uploads.

Once the disk lacks a blob, Bazel can't use the action results that name it. Every six hours, the server deletes such results. It then logs the event `check` with two numbers: the results that it read, and the results that it deleted.

## Delete a wrong result

If a build keeps getting a wrong result, delete it, and Bazel builds it again. Without the digest of the action, this deletes every result of the repository and its pull requests:

```sh
docker exec build-cache-cache-1 node /app/cache-server/forget.mjs OWNER/REPOSITORY [DIGEST]
```

## Start after a reboot

Docker can start before `Tailscale` has set the address, and then it leaves the container stopped. A boot task on the host runs [`start-on-boot.sh`](start-on-boot.sh) as root. The script waits up to five minutes for the address.

```sh
/bin/sh /path/to/build-cache/start-on-boot.sh
```

Until that task exists, start the cache by hand after a reboot. In its folder on the host, run:

```sh
docker-compose --env-file compose.env up -d
```

## Files on the host

| Path | Content |
| --- | --- |
| `compose.env` | `CACHE_BIND_ADDR`, `REGISTRY_CACHE_HOST`, `APP_DIR`, and `APP_COMMIT` |
| `app/COMMIT` | The code at that commit, which `APP_DIR` points to |
| `secrets/config.json` | The tokens and the `s3` object, mode 400 for user 10002 |
| `data` | The entries, for user 10002 |

To go back to an older commit, set `APP_DIR` and `APP_COMMIT` to it and run `docker-compose --env-file compose.env up -d`.
