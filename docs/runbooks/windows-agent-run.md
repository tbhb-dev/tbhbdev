# Run an agent on a Windows machine

`tbhbdev agent windows` starts a run on a Windows machine over SSH. The harness edits, builds and tests there, and commits in a worktree of its own. It gets no GitHub token and doesn't push. You fetch its branch, sign the commits and push them from the launching host.

The machine takes one run at a time. A run has no sandbox: the harness has everything the account there can reach.

## Prepare the machine once

The command needs OpenSSH with PowerShell as its shell, Git, Python 3.15 as `py -3.15`, and a drive `E:`. It keeps everything in `E:\agent-runs`. For Claude runs, Claude Code is at `%USERPROFILE%\.local\bin\claude.exe`.

Check the sign-in, and sign in if `loggedIn` is `false`:

```sh
ssh agent@HOST '& "$env:USERPROFILE\.local\bin\claude.exe" auth status'
ssh -t agent@HOST '& "$env:USERPROFILE\.local\bin\claude.exe" auth login'
```

## Start, watch and stop a run

Run `launch` from a clone. The run starts at that clone's `HEAD`, with its Git name and email.

```sh
tbhbdev agent windows launch NAME --host agent@HOST --brief brief.md \
  --harness claude --model claude-opus-5-5
tbhbdev agent windows status NAME --host agent@HOST [--json]
tbhbdev agent windows kill NAME --host agent@HOST
```

`launch` prints `base=SHA repo=REPO`. Keep both for the next section. `status` and `kill` answer like `tbhbdev agent status` and `tbhbdev agent kill`. The fields `branch`, `pr`, `publication` and `exit_producer` are always null, because the run doesn't publish.

`--harness script` runs the brief as a Python script. Use it to try the machine without a model.

A run ends with exit code 137 when you stop it, or when less than 6 GB of memory are free. Stopping it ends everything it started. There's no time limit.

Read the output, which is in the harness's own format:

```sh
ssh agent@HOST 'Get-Content E:\agent-runs\runs\NAME\out -Tail 50'
```

## Fetch, sign and push

In a worktree that stands at `BASE`, fetch the branch and look at its commits. Each must be the agent's.

```sh
git fetch --no-tags --upload-pack='git upload-pack' \
  agent@HOST:E:/agent-runs/repos/REPO.git agent/NAME
git log --format='%h %an <%ae> | %cn <%ce> | %s' BASE..FETCH_HEAD
```

Then take them over, sign them with this host's key and push them as any run does, so that the hooks and checks run:

```sh
git merge --ff-only FETCH_HEAD
git rebase --force-rebase --rebase-merges --gpg-sign BASE
git push --set-upstream origin HEAD
```

A hook in the clone on the Windows machine writes the `Generated-by` line, and drops `Co-Authored-By` lines. The clone there has no remote, so merge the default branch here, after signing.

## What a run there can't do yet

- **Bazel.** Windows refuses to follow a junction or folder link that an account without administrator rights made, in a process that came in over SSH: `The path cannot be traversed because it contains an untrusted mount point.` Bazel needs those links, so it stops with `MODULE.bazel expected but not found at .../external/bazel_tools`. `go test` works, for packages that need no generated code.
- **Codex and agy.** The command starts neither.
- **Push, issues and pull requests.** The run has no GitHub token.
- **Run records.** `tbhbdev agent` `wait`, `log`, `diff` and `collect` don't know these runs.

## Remove old runs

Each run stays in `E:\agent-runs\runs\NAME`, and its branch in `E:\agent-runs\repos\REPO.git`. Remove them when no run is active. Use `rmdir`, because `Remove-Item -Recurse` in Windows PowerShell can follow a link into its target:

```sh
ssh agent@HOST 'cmd /c rmdir /s /q E:\agent-runs\runs\NAME'
ssh agent@HOST 'git -C E:\agent-runs\repos\REPO.git worktree prune; git -C E:\agent-runs\repos\REPO.git branch -D agent/NAME'
```
