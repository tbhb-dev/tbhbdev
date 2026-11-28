# Bazel R2 cache

A Bazel HTTP remote cache served by a Cloudflare Worker over R2, shared by the tbhb-dev repositories.

## Build and test

Run the Worker checks from the monorepo root.

```sh
bazelisk test --config=ci //factory/bazel-r2-cache/...
```

The suite builds the staging and production bundles and tests the Worker against an in-memory store. The project uses the shared TypeScript and Cloudflare rules in `lib/rules`.

`wrangler types` generates `worker-configuration.d.ts`. The type check uses the pinned `@cloudflare/workers-types` release dated October 22, 2026, and the Worker declares its own binding types. Deployment stays in the standalone repository.

## Use the cache in CI

Pin the standalone repository's `.github/actions/remote-cache` action by commit and pass both tokens. The action chooses a token based on the GitHub event.

| Event | Token | Pull request header |
| --- | --- | --- |
| Push to `main`, or `merge_group` | The repository's main token | None |
| `pull_request` | The org's PR token | `owner/repo/number` |
| Anything else | None. The job builds without the cache. | None |

```yaml
- uses: tbhb-dev/bazel-r2-cache/.github/actions/remote-cache@<commit>
  with:
    main-token: ${{ secrets.BAZEL_CACHE_TOKEN }}
    pr-token: ${{ secrets.BAZEL_CACHE_PR_TOKEN }}
```

To cap stalls during a cache call, the action writes `common:ci --remote_timeout` and `--remote_retries` to `~/.bazelrc`. Bazel reads that file after the repository's rc files, so the settings override the preset's `--remote_timeout=3600`. Bazel expands `--config=ci` after plain `common` lines, so the action uses the `common:ci` scope.

The defaults are 120 seconds and three retries. Set `remote-timeout` or `remote-retries` to whole numbers to override them. Bazel applies the timeout to each HTTP read and write. An upload can continue as long as bytes keep moving, and a stalled call fails after 120 seconds. With the defaults, a stalled lookup can take about 480 seconds plus backoff.

When a cache read fails, Bazel treats it as a miss. A failed upload logs a warning. The `--remote_local_fallback` flag applies to remote execution.

Pass the repository's token from `REPO_MAIN_TOKENS` to scope writes to its `ac/main/<owner>/<repo>/` namespace. A merge queue run then writes the same entries a push to `main` would.

A read or host token can read a repository's main action cache by setting `--remote_header=Bazel-Cache-Repository=owner/repo` in `~/.bazelrc`. The Worker looks up that repository's entries before the shared main entries. Hosts never write to a repository's main action cache.

Before a pull request can enter the merge queue, require approval and dismiss stale reviews. The queue builds the proposed merge and writes with the repository's main token, so unapproved changes could otherwise write main entries.

The main token is a secret of the main-only `cache` environment. To read it from a merge queue run, set `environment: cache` and allow the queue's `gh-readonly-queue/main/*` refs in the environment's deployment branch rules.
