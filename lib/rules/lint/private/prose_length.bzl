# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""A test that limits the estimated token count of Markdown files."""

load("@bazel_skylib//lib:shell.bzl", "shell")
load("//shell:defs.bzl", "SHELL_ATTRS", "SHELL_TOOLCHAINS", "shell_executable")

visibility("//lint/...")

_RUNNER = r"""#!/usr/bin/env bash
set -euo pipefail

status=0
check() {
  local bytes
  bytes=$(wc -c < "$1")
  if ((bytes > $3)); then
    printf 'prose_length: %s: %d.%02d estimated tokens (%d bytes), limit %d bytes\n' \
      "$2" "$((bytes / 4))" "$((bytes % 4 * 25))" "$bytes" "$3" >&2
    status=1
  fi
}
"""

def _prose_length_impl(ctx):
    if ctx.attr.max_tokens < 0:
        fail("max_tokens must be nonnegative")
    max_bytes = ctx.attr.max_tokens * 4
    baseline = json.decode(ctx.attr.ratchet)
    for path, size in baseline.items():
        if type(size) != "int" or size < 0:
            fail("ratchet entry for {} must be a nonnegative byte count".format(path))
    excluded = {path: True for path in ctx.attr.exclude}
    repo_prefix = "../{}/".format(ctx.label.repo_name) if ctx.label.repo_name else ""
    files = []
    commands = [_RUNNER]
    for file in ctx.files.srcs:
        if not file.basename.endswith(".md"):
            continue
        path = file.short_path.removeprefix(repo_prefix)
        if path.startswith("../"):
            fail("{} is outside the repository of {}".format(file.short_path, ctx.label))
        if path in excluded:
            continue
        files.append(file)
        commands.append("check {} {} {}".format(
            shell.quote(file.short_path),
            shell.quote(path),
            max(max_bytes, baseline.get(path, 0)),
        ))
    commands.append('exit "$status"\n')

    script = ctx.actions.declare_file(ctx.label.name + ".sh")
    ctx.actions.write(output = script, content = "\n".join(commands), is_executable = True)
    executable, runfiles = shell_executable(ctx, script, ctx.runfiles(files = files))
    return [DefaultInfo(executable = executable, runfiles = runfiles)]

_prose_length_test = rule(
    implementation = _prose_length_impl,
    test = True,
    toolchains = SHELL_TOOLCHAINS,
    attrs = SHELL_ATTRS | {
        "exclude": attr.string_list(),
        "max_tokens": attr.int(mandatory = True),
        "ratchet": attr.string(mandatory = True),
        "srcs": attr.label_list(allow_files = True, mandatory = True),
    },
)

def prose_length_test(name, srcs, max_tokens, exclude = [], ratchet = {}, **kwargs):
    """Fails when any Markdown file exceeds its token budget.

    The estimate is the file's byte count divided by four. In strict mode,
    every checked file uses the same limit. To ratchet existing oversized
    files, record their current byte counts in `ratchet` and lower those
    entries as the files shrink. New files use the strict limit.

    Args:
        name: Target name.
        srcs: Files from this repository to check, usually a `repo_files` target.
            Only paths ending in `.md` are checked.
        max_tokens: Nonnegative estimated token limit per file.
        exclude: Exact repository-relative paths to skip.
        ratchet: Exact repository-relative paths mapped to baseline byte counts.
            A listed file may use the greater of its baseline and the strict
            limit. Omit the map to apply strict mode to every file.
        **kwargs: Common Bazel test attributes.
    """
    _prose_length_test(
        name = name,
        srcs = srcs,
        max_tokens = max_tokens,
        exclude = exclude,
        ratchet = json.encode(ratchet),
        **kwargs
    )
