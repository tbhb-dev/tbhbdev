# Run an agent on a Windows machine

Use `tbhbdev agent windows` to run a coding agent on a Windows machine that you reach over SSH, so that it can edit, build, and test in one place. It commits there. Without a GitHub token it can't push, which leaves that step to you: once the run ends, you fetch its branch and sign the commits on the launching host before pushing them.

One run fits at a time. Because the harness runs without a sandbox, treat whatever the account on that machine can do as something the run can do, too.

## Prepare the machine once

The command needs OpenSSH with PowerShell as its shell, Git, Python 3.15 as `py -3.15`, and a drive `E:`. It keeps everything in `E:\agent-runs`. For Claude runs, Claude Code is at `%USERPROFILE%\.local\bin\claude.exe`.

Check the sign-in, and sign in if `loggedIn` is `false`:

```sh
ssh agent@HOST '& "$env:USERPROFILE\.local\bin\claude.exe" auth status'
ssh -t agent@HOST '& "$env:USERPROFILE\.local\bin\claude.exe" auth login'
```

## Start, watch, and stop a run

Run `launch` from a clone. The run starts at that clone's `HEAD` and commits under that clone's Git identity.

```sh
tbhbdev agent windows launch NAME --host agent@HOST --brief brief.md \
  --harness claude --model claude-opus-5-5
tbhbdev agent windows status NAME --host agent@HOST [--json]
tbhbdev agent windows kill NAME --host agent@HOST
```

`launch` prints `base=SHA repo=REPO` when the supervisor has claimed the run. Keep both for the next section. If the connection drops, `launch` asks the machine if the supervisor claimed the upload. If it says the run didn't start, you can reuse the name. If the state is unknown, run the `status` command it prints. A status request that times out returns `phase` and `exit_code` as `unknown` in JSON.

The upload has a two-minute limit. Text status shows the name, phase, exit code, and reason when present. The JSON fields `branch`, `pr`, `publication` and `exit_producer` are always null, because the run doesn't publish.

`--harness script` runs the brief as a Python script. Use it to try the machine without a model.

A run ends with exit code 137 when you stop it, or when less than 6 GB of memory are free. Stopping it ends everything it started. There's no time limit.

Read the output, which is in the harness's own format:

```sh
ssh agent@HOST 'Get-Content E:\agent-runs\runs\NAME\out -Tail 50'
```

## Fetch, sign, and push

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

## Limits

- **Bazel.** Windows refuses to follow a junction or folder link that an account without administrator rights made, in a process that came in over SSH: `The path cannot be traversed because it contains an untrusted mount point.` Bazel needs those links, so it stops with `MODULE.bazel expected but not found at .../external/bazel_tools`. `go test` works for packages that don't need generated code.
- **Codex and agy.** The command starts Claude Code and scripts. It doesn't start these two.
- **Push, issues, and pull requests.** These need a GitHub token, which the run doesn't have.
- **Run records.** `tbhbdev agent` `wait`, `log`, `diff` and `collect` don't know these runs.

## Remove old runs

Each run stays in `E:\agent-runs\runs\NAME`, and its branch in `E:\agent-runs\repos\REPO.git`. Remove old runs created before launch recovery and use fresh run records. Remove records when no run is active. Use `rmdir`, because `Remove-Item -Recurse` in Windows PowerShell can follow a link into its target:

```sh
ssh agent@HOST 'cmd /c rmdir /s /q E:\agent-runs\runs\NAME'
ssh agent@HOST 'Remove-Item E:\agent-runs\NAME.lock -ErrorAction SilentlyContinue'
ssh agent@HOST 'git -C E:\agent-runs\repos\REPO.git worktree prune; git -C E:\agent-runs\repos\REPO.git branch -D agent/NAME'
```
