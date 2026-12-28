---
type: Readme
title: Bazel remote cache on the storage host
description: The Compose project that serves the Bazel remote cache from the primary storage host, who may use it, and how it starts after a reboot.
tags: [bazel, cache, docker]
status: draft
---

# Bazel remote cache on the storage host

The `build-cache` Compose project runs [`factory/cache-server`](../../../factory/cache-server/README.md) on the primary storage host.

## Who reaches it

The network policy lets build hosts, lab hosts, and CI's jobs connect to TCP port 8480 on the host's `Tailscale` address, and the operator's own devices can connect too. It blocks everyone else. A job on GitHub's runners joins the private network first, with a key for the cache alone.

`CACHE_BIND_ADDR` in `compose.env` has to be the `Tailscale` address. The server speaks plain HTTP, and clients send their token in a header. `WireGuard` encrypts that traffic, and no other network on the host does.

## Who writes what

Main's token writes `ac/main`, and a pull request's token writes the entries of that pull request. Hosts and developers have read tokens, which can't write. The server hashes each uploaded blob and refuses one that doesn't match its digest.

## One instance and its disk

One container runs four processes on a local disk, which holds the only copy of each entry. After a loss of that disk, Bazel builds everything again and fills the cache.

## Expiry and size

A blob goes 21 days after its last use. The server counts an action result's 7 or 14 days from its upload. The server also refuses uploads while the volume has less than 2 TiB free.

Once the disk lacks a blob, Bazel can't use the action results that name it. Every six hours, the server deletes such results. It then logs the event `check` with the number of results that it read, and the number that it deleted from each part.

## Numbers

On port 9464 of the container, the server offers its numbers in Prometheus's text format. A collector has to join the project's network, because the Compose project doesn't publish that port. To look at them by hand, run this on the host:

```sh
docker exec build-cache-cache-1 node -e "fetch('http://127.0.0.1:9464').then((r) => r.text()).then(console.log)"
```

| Name, after `bazel_cache_` | Content |
| --- | --- |
| `requests_total` | Requests by `repository`, `role`, `kind`, and `result`. The kind is `ac` for action results and `cas` for blobs. |
| `bytes_total` | Bytes read and written by `repository`. A blob that the server compresses counts with its compressed size, and an upload of a blob that's already there doesn't count. |
| `request_seconds` | How long requests take, as a histogram |
| `errors_total` | Failed requests by `cause`: the server, or a client that hung up |
| `incomplete_results_total` | Results without all their blobs, which the server deleted |
| `expired_total` | Entries that the server deleted because of their age |
| `results` | Action results at the last check |
| `check_finished_seconds` | When the last check finished, or when the server started |
| `disk_free_bytes`, `disk_reserve_bytes` | Free space, and the limit under which the server refuses uploads |
| `worker_exits_total` | How often one of the four processes ended |

For the hit rate, use the kind `ac` alone, because Bazel asks for a blob only after a hit. The label `repository` names repositories with a main token, and `other` stands for the rest. The entries of the check after a deploy don't count.

## Log

The server writes one line of JSON for each stored result, each cleanup, and each request that fails because of an error in the server. Refused requests appear in the metrics and not in the log. The key of a stored result shows where it came from:

- `ac/main/OWNER/REPOSITORY/DIGEST` is a result from main. Each repository has its own token for these, so the key is certain.
- `ac/pr/OWNER/REPOSITORY/NUMBER/DIGEST` is a result from a pull request. All pull requests share one token, and the client sends the repository and the number itself. The server can't check them.

In Loki, the log is at `{service_name="build-cache"}`. Docker sends each line there through the host's Alloy and never waits for an answer. While Alloy restarts, its lines are missing, and so are most lines of a burst of hundreds at once. Machines on the host's network segment could add false ones. Don't delete, block, or alert on anything because of a line in Loki alone.

On the host, Docker has every line. To look up a result, run this there:

```sh
docker logs -t build-cache-cache-1 | grep DIGEST
```

Docker keeps the newest 250 MB of the log, and a deploy starts a new one.

## Delete a wrong result

If a build keeps getting a wrong result, delete it, and Bazel builds it again. Without the digest of the action, this deletes every result of the repository and its pull requests:

```sh
docker exec build-cache-cache-1 node /app/cache-server/forget.mjs OWNER/REPOSITORY [DIGEST]
```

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
| `secrets/config.json` | The tokens, mode 400 for user 10002 |
| `data` | The entries, for user 10002 |

To go back to an older commit, set `APP_DIR` and `APP_COMMIT` to it and run `docker-compose --env-file compose.env up -d`.
