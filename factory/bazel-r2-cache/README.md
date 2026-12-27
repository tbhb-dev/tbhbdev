# Bazel remote cache

The request handler of the Bazel HTTP remote cache. [`factory/cache-server`](../cache-server) serves it, and [`ops/apps/build-cache`](../../ops/apps/build-cache/README.md) runs that server on the storage host. The handler checks the token, the size, and the digest of each request, and decides which entries a token can read and write.

## Build and test

From the monorepo root, run the checks of both folders.

```sh
bazelisk test --config=ci //factory/bazel-r2-cache/... //factory/cache-server/...
```

For runtime types, the build uses the pinned `@cloudflare/workers-types` release dated December 10, 2026.

## Tokens

The server reads its tokens from a JSON file. For most keys, the value is one token. `READ_TOKENS`, `HOST_TOKENS`, and `REPO_MAIN_TOKENS` take a list with commas.

| Key | Reads | Writes |
| --- | --- | --- |
| `REPO_MAIN_TOKENS`, as `owner/repo=token` | The repository's main results, and all blobs | The same |
| `PR_TOKEN` | The pull request's results, then its repository's main results, and all blobs | The pull request's results, and blobs |
| `READ_TOKENS` | A repository's main results, and all blobs | Nothing |
| `HOST_TOKENS` | A repository's main results, then the hosts' results, and all blobs | The hosts' results, and blobs |
| `E2E_TOKEN` | Entries of the check after a deploy | The same |

A request with the pull request token names its pull request in the header `Bazel-Cache-Pull-Request`, as `owner/repo/number`. A request with a read or host token names the repository. Put this line in the repository's own `.bazelrc`, because `~/.bazelrc` serves every repository:

```sh
common --remote_header=Bazel-Cache-Repository=owner/repo
```

Without that header, the cache has no results for a read token.

## Use the cache in CI

The action [`remote-cache`](../../.github/actions/remote-cache/action.yml) joins the private network, checks that the cache answers, and only then writes its address and one of two tokens into Bazel's settings, because a job has to build without the cache too.

| Event | Token | Pull request header |
| --- | --- | --- |
| Push to `main`, or `merge_group` | The repository's main token | None |
| `pull_request` | The organization's pull request token | `owner/repo/number` |
| Anything else | None. The job builds without the cache. | None |

Merge queue jobs write the same entries as a push to `main`. Require approval before queueing, and dismiss stale reviews before a pull request can enter the queue.

To read the main token in a merge queue job, set `environment: cache`. Allow the queue's `gh-readonly-queue/main/*` refs in the environment's deployment branch rules alongside `main`.

## Run the server

```sh
CONFIG_FILE=config.json DATA_DIR=data PORT=8080 node factory/cache-server/main.mjs
```

The server refuses uploads while the disk has less than `MIN_FREE_BYTES` free, and goes on answering reads. It deletes a blob 21 days after its last use, and an action result 7 or 14 days after its upload. An upload has at most 64 MiB, and an action result at most 4 MiB.

The server speaks plain HTTP. Publish its port only on a network that encrypts traffic, as [the container definition](../../ops/apps/build-cache/compose.yaml) does.

After a deploy, `run` in [`e2e.mjs`](../cache-server/e2e.mjs) checks the running server with the `E2E_TOKEN`, and that the new version answers.
