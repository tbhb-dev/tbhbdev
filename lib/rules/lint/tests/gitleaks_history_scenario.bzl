# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Runs a `gitleaks_history` target against a throwaway repository."""

load("@bazel_skylib//lib:shell.bzl", "shell")
load("//shell:defs.bzl", "SHELL_ATTRS", "SHELL_TOOLCHAINS", "path_dir", "shell_executable")

_DRIVER = """#!/usr/bin/env bash
set -euo pipefail
export PATH="$PWD/{git_dir}:$PATH" GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_TEMPLATE_DIR=
repo="$TEST_TMPDIR/repo"
mkdir -p "$repo"
git -C "$repo" init -q
git -C "$repo" config user.email test@example.invalid
git -C "$repo" config user.name test
commit() {{
  git -C "$repo" add -A
  git -C "$repo" commit -q --allow-empty -m "$1"
}}
case {scenario} in
  clean)
    echo hello >"$repo/a.txt"
    commit clean
    ;;
  secret)
    # Assembled here, so no key sits in this repository's history.
    printf 'aws_access_key_id = %s%s\\n' AKIA Z7Q3XK2M5TNB4VWR >"$repo/creds.txt"
    commit secret
    ;;
  other_branch)
    # The checked-out branch is clean; another branch holds the key, as an
    # open pull request's ref does in a full-depth CI checkout.
    echo hello >"$repo/a.txt"
    commit clean
    git -C "$repo" checkout -q -b other
    printf 'aws_access_key_id = %s%s\\n' AKIA Z7Q3XK2M5TNB4VWR >"$repo/creds.txt"
    commit secret
    git -C "$repo" checkout -q -
    ;;
  range_base_secret|range_added|range_binary|range_corrupt|range_rename_added)
    echo hello >"$repo/a.txt"
    commit base
    if [[ {scenario} == range_base_secret ]]; then
      printf 'aws_access_key_id = %s%s\\n' AKIA Z7Q3XK2M5TNB4VWR >"$repo/creds.txt"
      commit secret
      rm "$repo/creds.txt"
      commit removed
    fi
    git -C "$repo" branch -m base
    git -C "$repo" checkout -q -b pr
    case {scenario} in
      range_base_secret)
        echo change >>"$repo/a.txt"
        commit change
        ;;
      range_added|range_corrupt)
        echo change >>"$repo/a.txt"
        commit change
        ;;
      range_binary)
        printf '\\0binary content\\n' >"$repo/binary.dat"
        commit binary
        ;;
      range_rename_added)
        git -C "$repo" mv a.txt renamed.txt
        echo change >>"$repo/renamed.txt"
        commit changed
        ;;
    esac
    git -C "$repo" checkout -q base
    git -C "$repo" merge -q --no-ff pr -m merge
    if [[ {scenario} == range_corrupt ]]; then
      blob=$(git -C "$repo" rev-parse HEAD:a.txt)
      rm -f "$repo/.git/objects/${{blob:0:2}}/${{blob:2}}"
    fi
    ;;
  test_clean|test_secret|test_old_secret|test_unset)
    # gitleaks_history_test: the range is the second commit of the repository.
    if [[ {scenario} == test_old_secret ]]; then
      printf 'aws_access_key_id = %s%s\\n' AKIA Z7Q3XK2M5TNB4VWR >"$repo/creds.txt"
      commit old_secret
      rm "$repo/creds.txt"
      commit removed
    fi
    echo hello >"$repo/a.txt"
    commit base
    if [[ {scenario} == test_secret ]]; then
      printf 'aws_access_key_id = %s%s\\n' AKIA Z7Q3XK2M5TNB4VWR >"$repo/creds.txt"
    else
      echo change >>"$repo/a.txt"
    fi
    commit change
    if [[ {scenario} != test_unset ]]; then
      export GITLEAKS_HISTORY_RANGE="$(git -C "$repo" rev-parse HEAD~1)..$(git -C "$repo" rev-parse HEAD)"
    fi
    ;;
  staged_clean | staged_secret)
    echo hello >"$repo/a.txt"
    commit base
    if [[ {scenario} == staged_secret ]]; then
      printf 'aws_access_key_id = %s%s\\n' AKIA Z7Q3XK2M5TNB4VWR >"$repo/creds.txt"
    else
      echo change >"$repo/creds.txt"
    fi
    git -C "$repo" add creds.txt
    ;;
  no_commits) ;;
  no_content) commit empty ;;
  corrupt)
    echo hello >"$repo/a.txt"
    commit corrupt
    blob=$(git -C "$repo" rev-parse HEAD:a.txt)
    rm -f "$repo/.git/objects/${{blob:0:2}}/${{blob:2}}"
    ;;
esac
status=0
BUILD_WORKSPACE_DIRECTORY="$repo" "$PWD/{subject}" {args} >"$TEST_TMPDIR/output" 2>&1 || status=$?
cat "$TEST_TMPDIR/output"
exit "$status"
"""

def _gitleaks_history_scenario_test_impl(ctx):
    driver = ctx.actions.declare_file(ctx.label.name + ".sh")
    ctx.actions.write(
        output = driver,
        content = _DRIVER.format(
            args = " ".join([shell.quote(arg) for arg in ctx.attr.subject_args]),
            git_dir = path_dir(ctx.attr.git),
            scenario = ctx.attr.scenario,
            subject = ctx.executable.subject.short_path,
        ),
        is_executable = True,
    )
    runfiles = ctx.runfiles(files = [ctx.executable.subject, ctx.executable.git])
    runfiles = runfiles.merge(ctx.attr.subject[DefaultInfo].default_runfiles)
    runfiles = runfiles.merge(ctx.attr.git[DefaultInfo].default_runfiles)
    executable, runfiles = shell_executable(ctx, driver, runfiles)
    return [DefaultInfo(executable = executable, runfiles = runfiles)]

gitleaks_history_scenario_test = rule(
    implementation = _gitleaks_history_scenario_test_impl,
    test = True,
    toolchains = SHELL_TOOLCHAINS,
    attrs = SHELL_ATTRS | {
        "git": attr.label(default = "@tbhb_rules_git//:git", executable = True, cfg = "target", allow_files = True),
        "scenario": attr.string(mandatory = True, values = ["clean", "corrupt", "no_commits", "no_content", "other_branch", "range_added", "range_base_secret", "range_binary", "range_corrupt", "range_rename_added", "secret", "staged_clean", "staged_secret", "test_clean", "test_old_secret", "test_secret", "test_unset"]),
        "subject": attr.label(mandatory = True, executable = True, cfg = "target"),
        "subject_args": attr.string_list(doc = "Arguments passed to the subject."),
    },
)
