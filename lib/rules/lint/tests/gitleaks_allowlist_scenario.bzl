# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Exercises the committed policy with tokens suppressed by the default allowlist."""

load("//shell:defs.bzl", "SHELL_ATTRS", "SHELL_TOOLCHAINS", "path_dir", "shell_executable")

# Split the made-up token so no credential sits in the repository's history.
GITLEAKS_ALLOWLIST_FIXTURE = """printf 'api_key = %s%s # /home/x/.codex/auth.json\\n' true Kj82Fd90cYbqJ6uV3nW7sH1p
"""

# A go.sum checksum line whose module path holds "api"; the hash is public.
# Split so this file's own lines stay clean under the scan.
GO_SUM_MODULE = "github.com/acme/api v1.2.3"
GO_SUM_HASH = "gCcQH4NWwNzKNSZECKA7HFLmPqPzLjpi1wdn/9jHybE="

GITLEAKS_PATH_FIXTURE = """printf '<add key="Password" value="/home/x/.codex/auth.json %s%s" />\\n' Kj82Fd90 cYbqJ6uV3nW7sH1p
"""

_DRIVER = """#!/usr/bin/env bash
set -euo pipefail
subject="$PWD/{subject}"
export PATH="$PWD/{git_dir}:$PATH" GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_TEMPLATE_DIR=
work="$TEST_TMPDIR/work"
mkdir -p "$work"
cp '{config}' "$work/.gitleaks.toml"
(
  {fixture}
) >"$work/creds.txt"
# The path regex at upstream config/gitleaks.toml:64 suppresses this value.
(
  {path_fixture}
) >"$work/nuget.config"
status=0
case {scenario} in
  defaults)
    printf '[extend]\\nuseDefault = true\\n' >"$work/defaults.toml"
    "$subject" dir --no-banner --redact --verbose --config "$work/defaults.toml" "$work/creds.txt" >"$work/out" 2>&1 || status=$?
    "$subject" dir --no-banner --redact --verbose --config "$work/defaults.toml" "$work/nuget.config" >>"$work/out" 2>&1 || status=$?
    ;;
  tree) "$subject" >"$work/out" 2>&1 || status=$? ;;
  text) BUILD_WORKSPACE_DIRECTORY="$work" "$subject" --verbose <"$work/creds.txt" >"$work/out" 2>&1 || status=$? ;;
  private)
    export GITLEAKS_CONFIG_TOML='[extend]
path = ".gitleaks.toml"
[[rules]]
id = "tbhb-private-canary"
regex = "canary-never-present"
[[rules]]
id = "credential-path"
regex = '"'''/home/[a-z]+/\\.codex/auth\\.json'''"'
'
    cd "$work"
    "$subject" dir --no-banner --redact --verbose --config .gitleaks.toml creds.txt >out 2>&1 || status=$?
    ;;
  staged)
    git -C "$work" init -q
    git -C "$work" add creds.txt
    cd "$work"
    "$subject" git --pre-commit --staged --redact --no-banner --verbose --config .gitleaks.toml >out 2>&1 || status=$?
    ;;
  history)
    git -C "$work" init -q
    git -C "$work" config user.email test@example.invalid
    git -C "$work" config user.name test
    git -C "$work" add creds.txt nuget.config
    git -C "$work" commit -qm fixture
    git -C "$work" rm -q creds.txt nuget.config
    git -C "$work" commit -qm removed
    BUILD_WORKSPACE_DIRECTORY="$work" "$subject" --log-opts=HEAD >"$work/out" 2>&1 || status=$?
    ;;
  singular_allowlist)
    rm "$work/creds.txt" "$work/nuget.config"
    printf '[[rules]]\\nid = "credential-absolute-path"\\ndescription = "Credential path"\\nregex = '"'''/home/[a-z]+/\\.codex/auth\\.json'''"'\\n\\n[allowlist]\\ndescription = "Existing exceptions"\\npaths = ['"'''^ignored/'''"']\\n' >"$work/.gitleaks.toml"
    mkdir -p "$work/docs" "$work/ignored"
    printf '/home/x/.codex/auth.json\\n' >"$work/docs/x.md"
    printf '/home/x/.codex/auth.json\\n' >"$work/ignored/x.md"
    (cd "$work" && "$subject" dir --no-banner --redact --verbose --config .gitleaks.toml .) >"$work/out" 2>&1 || status=$?
    ;;
  own_config_tree)
    rm "$work/creds.txt" "$work/nuget.config"
    printf '[[rules]]\\nid = "credential-absolute-path"\\ndescription = "Credential path"\\nregex = '"'''/home/[a-z]+/\\.codex/auth\\.json'''"'\\n# /home/x/.codex/auth.json\\n' >"$work/.gitleaks.toml"
    echo hello >"$work/a.txt"
    (cd "$work" && "$subject" dir --no-banner --redact --verbose --config .gitleaks.toml .) >"$work/out" 2>&1 || status=$?
    cat "$work/out"
    [[ $status == 0 ]]
    grep -q 'no leaks found' "$work/out"
    mkdir -p "$work/docs" "$work/sub"
    printf '/home/x/.codex/auth.json\\n' >"$work/docs/x.md"
    printf '/home/x/.codex/auth.json\\n' >"$work/sub/.gitleaks.toml"
    (printf '# '; {fixture}) >>"$work/.gitleaks.toml"
    (cd "$work" && "$subject" dir --no-banner --redact --verbose --config .gitleaks.toml .) >"$work/out" 2>&1 || status=$?
    ;;
  go_sum)
    rm "$work/creds.txt" "$work/nuget.config"
    mkdir -p "$work/sub"
    printf '%s h1:%s\\n' '{go_sum_module}' '{go_sum_hash}' >"$work/go.sum"
    cp "$work/go.sum" "$work/sub/go.sum"
    cp "$work/go.sum" "$work/notes.txt"
    (cd "$work" && "$subject" dir --no-banner --redact --verbose --config .gitleaks.toml .) >"$work/out" 2>&1 || status=$?
    ;;
  own_config_history)
    rm "$work/creds.txt" "$work/nuget.config"
    printf '[[rules]]\\nid = "credential-absolute-path"\\ndescription = "Credential path"\\nregex = '"'''/home/[a-z]+/\\.codex/auth\\.json'''"'\\n# /home/x/.codex/auth.json\\n' >"$work/.gitleaks.toml"
    echo hello >"$work/a.txt"
    git -C "$work" init -q
    git -C "$work" config user.email test@example.invalid
    git -C "$work" config user.name test
    git -C "$work" add .gitleaks.toml a.txt
    git -C "$work" commit -qm own_config
    BUILD_WORKSPACE_DIRECTORY="$work" "$subject" --log-opts=HEAD >"$work/out" 2>&1 || status=$?
    cat "$work/out"
    [[ $status == 0 ]]
    grep -q 'no leaks found' "$work/out"
    mkdir -p "$work/docs" "$work/sub"
    printf '/home/x/.codex/auth.json\\n' >"$work/docs/x.md"
    printf '/home/x/.codex/auth.json\\n' >"$work/sub/.gitleaks.toml"
    (printf '# '; {fixture}) >>"$work/.gitleaks.toml"
    git -C "$work" add docs/x.md sub/.gitleaks.toml .gitleaks.toml
    git -C "$work" commit -qm other_path
    BUILD_WORKSPACE_DIRECTORY="$work" "$subject" --log-opts=HEAD >"$work/out" 2>&1 || status=$?
    ;;
esac
cat "$work/out"
if [[ {scenario} == defaults ]]; then
  [[ $status == 0 ]] && grep -q 'no leaks found' "$work/out"
elif [[ {scenario} == singular_allowlist ]]; then
  [[ $status == 1 ]]
  grep -Eq 'RuleID: +credential-absolute-path' "$work/out"
  grep -Eq 'File: +docs/x\\.md' "$work/out"
  ! grep -Eq 'File: +ignored/' "$work/out"
elif [[ {scenario} == go_sum ]]; then
  [[ $status == 1 ]]
  grep -Eq 'RuleID: +generic-api-key' "$work/out"
  grep -Eq 'File: +notes\\.txt' "$work/out"
  ! grep -Eq 'File: +(sub/)?go\\.sum' "$work/out"
elif [[ {scenario} == own_config_* ]]; then
  [[ $status == 1 ]]
  grep -Eq 'RuleID: +credential-absolute-path' "$work/out"
  grep -Eq 'File: +docs/x\\.md' "$work/out"
  grep -Eq 'File: +sub/\\.gitleaks\\.toml' "$work/out"
  grep -Eq 'RuleID: +generic-api-key' "$work/out"
  grep -Eq 'Fingerprint: +([0-9a-f]+:)?\\.gitleaks\\.toml:generic-api-key:' "$work/out"
  ! grep -Eq 'Fingerprint: +([0-9a-f]+:)?\\.gitleaks\\.toml:credential-absolute-path:' "$work/out"
else
  [[ $status == 1 ]] && grep -Eq 'RuleID: +generic-api-key' "$work/out"
  if [[ {scenario} == private ]]; then
    grep -Eq 'RuleID: +credential-path' "$work/out"
  elif [[ {scenario} == history || {scenario} == tree ]]; then
    grep -Eq 'RuleID: +nuget-config-password' "$work/out"
  fi
fi
"""

def _scenario_impl(ctx):
    script = ctx.actions.declare_file(ctx.label.name + ".sh")
    ctx.actions.write(
        script,
        _DRIVER.format(
            config = ctx.file.config.short_path,
            fixture = GITLEAKS_ALLOWLIST_FIXTURE,
            go_sum_hash = GO_SUM_HASH,
            go_sum_module = GO_SUM_MODULE,
            path_fixture = GITLEAKS_PATH_FIXTURE,
            git_dir = path_dir(ctx.attr.git),
            scenario = ctx.attr.scenario,
            subject = ctx.executable.subject.short_path,
        ),
        is_executable = True,
    )
    runfiles = ctx.runfiles(files = [ctx.file.config, ctx.executable.subject, ctx.executable.git])
    for target in [ctx.attr.subject, ctx.attr.git]:
        runfiles = runfiles.merge(target[DefaultInfo].default_runfiles)
    executable, runfiles = shell_executable(ctx, script, runfiles)
    return [DefaultInfo(executable = executable, runfiles = runfiles)]

gitleaks_allowlist_scenario_test = rule(
    implementation = _scenario_impl,
    test = True,
    toolchains = SHELL_TOOLCHAINS,
    attrs = SHELL_ATTRS | {
        "config": attr.label(default = "//:.gitleaks.toml", allow_single_file = True),
        "git": attr.label(default = "@tbhb_rules_git//:git", executable = True, cfg = "target", allow_files = True),
        "scenario": attr.string(mandatory = True, values = ["defaults", "go_sum", "history", "own_config_history", "own_config_tree", "private", "singular_allowlist", "staged", "text", "tree"]),
        "subject": attr.label(mandatory = True, executable = True, cfg = "target"),
    },
)

_CONFIG_DRIVER = """#!/usr/bin/env bash
set -euo pipefail
export PATH="$PWD/{git_dir}:$PATH"
workspace="$PWD/{workspace}"
"$PWD/{subject}" --check --root "$workspace"
# A pin bump must fail before regeneration, even if the base is unchanged.
while [[ -L $workspace ]]; do
  target=$(readlink "$workspace")
  if [[ $target == /* ]]; then
    workspace=$target
  else
    workspace="$(dirname "$workspace")/$target"
  fi
done
root=$(dirname "$workspace")
stale="$TEST_TMPDIR/stale"
mkdir -p "$stale/pins" "$stale/lint/gitleaks"
sed 's@gitleaks/releases/download/v@gitleaks/releases/download/v0.@g' "$root/pins/extensions.bzl" >"$stale/pins/extensions.bzl"
cp "$root/lint/gitleaks/upstream.json" "$stale/lint/gitleaks/upstream.json"
if "$PWD/{subject}" --check --root "$stale" >"$stale/out" 2>&1; then
  echo "FAIL: a pin bump passed without regeneration" >&2
  exit 1
fi
grep -q 'Gitleaks pin changed' "$stale/out"
echo 'PASS: pin bump requires regeneration'
"""

def _config_test_impl(ctx):
    script = ctx.actions.declare_file(ctx.label.name + ".sh")
    ctx.actions.write(
        script,
        _CONFIG_DRIVER.format(
            git_dir = path_dir(ctx.attr.git),
            subject = ctx.executable.subject.short_path,
            workspace = ctx.file.workspace.short_path,
        ),
        is_executable = True,
    )
    runfiles = ctx.runfiles(files = [ctx.file.workspace, ctx.executable.subject, ctx.executable.git])
    for target in [ctx.attr.subject, ctx.attr.git]:
        runfiles = runfiles.merge(target[DefaultInfo].default_runfiles)
    executable, runfiles = shell_executable(ctx, script, runfiles)
    return [DefaultInfo(executable = executable, runfiles = runfiles)]

gitleaks_configs_test = rule(
    implementation = _config_test_impl,
    test = True,
    toolchains = SHELL_TOOLCHAINS,
    attrs = SHELL_ATTRS | {
        "git": attr.label(default = "@tbhb_rules_git//:git", executable = True, cfg = "target", allow_files = True),
        "subject": attr.label(default = "//lint/gitleaks:check", executable = True, cfg = "target"),
        "workspace": attr.label(default = "//:.gitleaks.toml", allow_single_file = True),
    },
)
