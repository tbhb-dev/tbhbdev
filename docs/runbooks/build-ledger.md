# Record build arms and join their outcomes

The build rotation assigns each build an arm, and a nightly join writes one outcome row per build. Run both through `tbhbdev build-ledger`. Keep the builds file and the ledger on the host that launches builds, outside any checkout.

## Record a build at launch

Call `assign` with the issue key before launch. It prints the arm that the hash of the key picks from equal weights. The same key always gets the same arm.

```sh
tbhbdev build-ledger assign "$issue_key"
```

When the build starts, call `start` with the same key. It appends one record to the builds file and prints the arm that runs. Pass `--ran` when the assigned arm was out of capacity and the build runs on another arm. The record keeps both arms.

```sh
tbhbdev build-ledger start "$issue_key" "$run" --branch "$branch" --repo "$owner/$repo" --builds "$builds"
```

When the build runs on another arm, add `--ran`:

```sh
tbhbdev build-ledger start "$issue_key" "$run" --branch "$branch" --repo "$owner/$repo" --builds "$builds" --ran "$arm"
```

## Join outcomes nightly

Schedule `join` once a night on the same host, with a GitHub token that can read pull requests.

```sh
tbhbdev build-ledger join --builds "$builds" --ledger "$ledger"
```

The join queries GitHub for each recorded branch and rewrites the ledger atomically. Each row records the pull request state, fix rounds, review rounds and `BLOCK` findings. Replays are safe. Pass `--pulls` with a JSON snapshot to join without querying GitHub.

## Check the ledger against GitHub

Pick 20 builds from the ledger. For each, compare the row's pull request state, review rounds and `BLOCK` count with the pull request on GitHub. Treat the join as correct when at most one build disagrees. After two weeks of nightly runs, confirm that the ledger holds rows for those two weeks.
