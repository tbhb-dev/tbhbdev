# Bazel remote cache

A Bazel HTTP remote cache served by a Cloudflare Worker over R2, shared by the tbhb-dev repositories.

## Build and test

From the monorepo root, run the Worker checks.

```sh
bazelisk test --config=ci //factory/bazel-r2-cache/...
```

Both bundles build during the test run. Local end-to-end tests serve the Worker with an in-memory store. TypeScript and Cloudflare rules come from `lib/rules`.

For runtime types, the build uses the pinned `@cloudflare/workers-types` release dated October 22, 2026. The Worker declares its own binding types. Wrangler can generate `worker-configuration.d.ts` with `wrangler types`. Deployment stays in the standalone repository.

## Use the cache in CI

Pin the standalone repository's `.github/actions/remote-cache` action by commit and pass both tokens. The action chooses a token based on the GitHub event.

| Event | Token | Pull request header |
| --- | --- | --- |
| Push to `main`, or `merge_group` | The repository's main token | None |
| `pull_request` | Organization-wide PR token | `owner/repo/number` |
| Anything else | None. The job builds without the cache. | None |

```yaml
- uses: tbhb-dev/bazel-r2-cache/.github/actions/remote-cache@<commit>
  with:
    main-token: ${{ secrets.BAZEL_CACHE_TOKEN }}
    pr-token: ${{ secrets.BAZEL_CACHE_PR_TOKEN }}
```

### Cache timeouts

The action writes `common:ci` settings for `--remote_timeout` and `--remote_retries` to `~/.bazelrc`. Bazel reads this file after the repository configuration. The action's timeout overrides the preset value of 3,600 seconds when Bazel uses `--config=ci`. Plain `common` lines load before the `--config=ci` settings.

If an HTTP read or write stalls, it fails after 120 seconds. An upload can continue while bytes move. With three retries, a stalled lookup can take about 480 seconds plus backoff. To change either setting, pass a whole number for `remote-timeout` or `remote-retries`.

A failed cache read counts as a miss. Upload failures log a warning. The `--remote_local_fallback` flag applies to remote execution.

### Repository tokens and the merge queue

Pass the repository's token from `REPO_MAIN_TOKENS` to scope writes to its `ac/main/<owner>/<repo>/` namespace. Merge queue jobs then write the same entries as a push to `main`.

With a read or host token, set `common --remote_header=Bazel-Cache-Repository=owner/repo` in the repository's own `.bazelrc` to look up repository entries before the shared main entries. Don't set it in `~/.bazelrc`, which serves every repository. Bazel reads the repository's file before the home file and sends the header from both, and the Worker takes the first value it receives. Host tokens grant read access.

Require approval before queueing. Dismiss stale reviews before a pull request can enter the merge queue, because the queue builds the proposed merge with permission to write main entries.

To read the main token in a merge queue job, set `environment: cache`. Allow the queue's `gh-readonly-queue/main/*` refs in the environment's deployment branch rules alongside `main`.

## Run the cache on your own host

[`cache-server`](../cache-server) serves the same request handler from Node, so tokens, namespaces, and digest checks match the Worker. It keeps entries on a local disk and copies each one to an S3 bucket in the background. Requests never wait for that copy. The server reads the bucket only for an entry that the disk doesn't have.

Give it a JSON file with the Worker's token secrets as keys. To turn on the copy, add an `s3` object with `endpoint`, `bucket`, `accessKey`, and `secretKey`. To read what the disk and the bucket lack from another cache, such as the Worker, add an `upstream` object with its `url` and a read `token`. Set `CONFIG_FILE`, `DATA_DIR`, and `PORT` to change the defaults.

```sh
CONFIG_FILE=config.json DATA_DIR=data PORT=8080 node factory/cache-server/main.mjs
```

The server refuses uploads while the disk has less than `MIN_FREE_BYTES` free, and goes on answering reads. It deletes a blob 21 days after its last use, and an action result 7 or 14 days after its upload.

The server speaks plain HTTP. Publish its port only on a network that encrypts traffic, as [the container definition](../../ops/apps/build-cache/compose.yaml) does.

## Cache metrics

To enable metrics for a Worker, set its `CACHE_METRICS_CONFIG` secret to a JSON object with `account`, `apiToken`, `scrapeToken`, and `environment`. Use a Cloudflare API token with Account Analytics Read access. Generate a separate bearer token for Alloy and use the Worker's environment, `stg` or `prd`.

Configure Alloy to scrape the Worker's HTTPS `/metrics` endpoint with the bearer token. Forward the samples to Mimir through the existing writer.

```alloy
prometheus.scrape "bazel_cache" {
  targets         = [{"__address__" = sys.env("BAZEL_CACHE_WORKER_ADDRESS")}]
  scheme          = "https"
  scrape_interval = "5m"
  authorization {
    credentials = sys.env("BAZEL_CACHE_METRICS_SCRAPE_TOKEN")
  }
  forward_to = [prometheus.remote_write.mimir.receiver]
}
```

Each completed read counts once for its request's namespace even if it hits a fallback. Writes count successful R2 puts. Labels identify the `namespace` (`main`, `pr`, or `repo`) and `kind` (`ac` or `cas`). The Worker excludes deployment probes. Counters weight sampled Analytics Engine points and reset five minutes after midnight in Coordinated Universal Time. Both R2 gauges use the most recent storage snapshot from the past day. Storage bytes include payload and metadata sizes.

After a CI run and two scrapes, query the hit ratio by namespace in Mimir.

```promql
sum by (namespace) (rate(bazel_cache_hits_total[30m]))
/
sum by (namespace) (rate(bazel_cache_reads_total[30m]))
```
