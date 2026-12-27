---
type: Readme
title: Bazel remote cache on the storage host
description: The Compose project that serves the Bazel remote cache from the primary storage host, who may use it, and how it starts after a reboot.
tags: [bazel, cache, docker, s3]
status: draft
---

# Bazel remote cache on the storage host

The `build-cache` Compose project runs [`factory/cache-server`](../../../factory/cache-server) on the primary storage host. It answers with the same request handler as the [Cloudflare Worker](../../../factory/bazel-r2-cache/README.md).

## Who reaches it

The network policy lets build hosts and lab hosts connect to TCP port 8480 on the host's `Tailscale` address, and the operator's own devices can connect too. It blocks everyone else. CI on GitHub's runners goes on using the Worker.

`CACHE_BIND_ADDR` in `compose.env` has to be the `Tailscale` address. The server speaks plain HTTP, and clients send their token in a header. `WireGuard` encrypts that traffic, and no other network on the host does.

## Who writes what

The tokens are the Worker's. Main's token writes `ac/main`, a pull request's token writes the entries of that pull request, and a host's token writes `ac/host`. The server hashes each uploaded blob and refuses one that doesn't match its digest.

## One instance and its store

One container runs four processes on a local disk. In the background, the server copies each entry to a bucket in the S3 store on the same host. It reads from the bucket when the disk lacks an entry. A server on an empty disk fills itself from the bucket that way.

CI writes to the Worker, and hosts have read tokens. When neither the disk nor the bucket has an entry, the server fetches it from the Worker and keeps it. That gives the hosts CI's results. An action result from the Worker stays for one day, because the Worker may delete the blobs that the result refers to. It doesn't go to the bucket.

## Expiry and size

The server deletes a blob 21 days after its last use, and an action result 7 or 14 days after its upload. A lifecycle rule on the bucket deletes each object 21 days after its upload. The bucket and the disk share one volume, and the server refuses uploads while it has less than 2 TiB free.

## Start after a reboot

Docker can start before `Tailscale` has set the address, and then it leaves the container stopped. To prevent that, the [boot script of the S3 store](../s3/start-on-boot.sh) also runs [`start-on-boot.sh`](start-on-boot.sh), which waits up to five minutes for the address. For this, both folders have to be next to each other on the host.

If the cache still doesn't run, start it by hand. In its folder on the host, run:

```sh
docker-compose --env-file compose.env up -d
```

## Files on the host

| Path | Content |
| --- | --- |
| `compose.env` | `CACHE_BIND_ADDR`, `REGISTRY_CACHE_HOST`, `APP_DIR`, and `APP_COMMIT` |
| `app/COMMIT` | The code at that commit, which `APP_DIR` points to |
| `secrets/config.json` | The tokens, and the `s3` and `upstream` objects, mode 400 for user 10002 |
| `data` | The entries, for user 10002 |

To go back to an older commit, set `APP_DIR` and `APP_COMMIT` to it and run `docker-compose --env-file compose.env up -d`.
