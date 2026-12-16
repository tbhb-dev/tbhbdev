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

The [build ledger playbook](../../ops/ansible/playbooks/build-ledger.yml) schedules `join` at 2 AM local time. Put the host that writes the builds file in the `build_ledger` inventory group and set its variables.

| Variable | Value |
| --- | --- |
| `build_ledger_account` | Account that writes the builds file |
| `build_ledger_cli` | Absolute path to the installed `tbhbdev` |
| `build_ledger_builds` | Absolute path to the builds file |
| `build_ledger_output` | Absolute path to the ledger |

Create the ledger directory first. The build account needs write access there and must be able to run `gh` without prompting when the scheduler starts the job.

From the repository root, apply the playbook using the deployment inventory.

```sh
ANSIBLE_CONFIG=ops/ansible/ansible.cfg uv run --project ops/ansible ansible-playbook \
  -i "$inventory" ops/ansible/playbooks/build-ledger.yml
```

On Linux, check `systemctl list-timers build-ledger.timer` and `journalctl -u build-ledger.service`. On macOS, check `sudo launchctl print system/dev.tbhb.build-ledger` and `build-ledger.log` in the ledger directory.

To run the join once as the build account, use the same paths as the scheduled job.

```sh
tbhbdev build-ledger join --builds "$builds" --ledger "$ledger"
```

The join queries GitHub for each recorded branch and rewrites the ledger atomically. Each row records the pull request state, fix rounds, review rounds and `BLOCK` findings. Replays are safe. Pass `--pulls` with a JSON snapshot to join without querying GitHub.

## Check the ledger against GitHub

Pick 20 builds from the ledger. Use each build's run to find its repository and branch in the builds file. Compare the row's pull request state, fix rounds, review rounds and `BLOCK` count with GitHub. Count a build once if any value differs. The check passes when at most one build disagrees.

After two weeks of nightly runs, use the launch records to confirm that the builds started during those two weeks each have a row in the ledger.
