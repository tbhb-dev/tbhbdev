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

By default, a stalled HTTP read or write fails after 120 seconds. An upload can continue while bytes move. With three retries, a stalled lookup can take about 480 seconds plus backoff. To change either setting, pass a whole number for `remote-timeout` or `remote-retries`.

A failed cache read counts as a miss. Upload failures log a warning. The `--remote_local_fallback` flag applies to remote execution.

### Repository tokens and the merge queue

Pass the repository's token from `REPO_MAIN_TOKENS` to scope writes to its `ac/main/<owner>/<repo>/` namespace. Merge queue jobs then write the same entries as a push to `main`.

With a read or host token, set `common --remote_header=Bazel-Cache-Repository=owner/repo` in `~/.bazelrc` to look up repository entries before the shared main entries. Host tokens grant read access.

Require approval before queueing. Dismiss stale reviews before a pull request can enter the merge queue, because the queue builds the proposed merge with permission to write main entries.

To read the main token in a merge queue job, set `environment: cache`. Allow the queue's `gh-readonly-queue/main/*` refs in the environment's deployment branch rules alongside `main`.
