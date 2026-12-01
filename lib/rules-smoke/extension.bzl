# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Makes the lib/rules e2e workspaces visible to Bazel as files.

lib/rules/ is in .bazelignore, so no label in this workspace reaches a file
under it. The `workspaces` repository rule finds each e2e workspace by path
(a MODULE.bazel in `e2e/` or `e2e/<name>/`), follows the `path = "..."` of its
local_path_override entries to the modules it consumes, and mirrors those
files, and only those, into a repository (and the preset every workspace's
.bazelrc imports). Each workspace gets a filegroup of
its own files and its modules' files, so a change to a module changes the
inputs of the workspaces that consume it and no others.

A BUILD file would make a package of its directory in the mirror, so the
mirror keeps it as `BUILD.bazel.mirror` and the test runner restores the name.
"""

visibility("//...")

RULES = "lib/rules"
MIRROR_SUFFIX = ".mirror"

# Directories no source of the repository sits in, as in lib/rules/REPO.bazel.
_SKIPPED = [".git", ".venv", "__pycache__", "mutants", ".worktrees", ".hypothesis", "tmp"]

# Each workspace's .bazelrc imports this preset, which sits above the modules.
_PRESET = RULES + "/preset.bazelrc"

# These workspaces need Xcode, so their tests run on a Mac.
_MACOS = ["lib/rules/apple/", "lib/rules/swift/"]

def _skipped(path):
    name = path.basename
    return (
        name in _SKIPPED or
        # Skip package installs and keep fixtures such as the Vitest mismatch.
        (name == "node_modules" and path.dirname.get_child("package.json").exists) or
        name.startswith(".bazel") or
        name.startswith("bazel-") or
        (name.startswith(".") and name.endswith("_cache"))
    )

def _rel(root, path):
    return str(path)[len(str(root)) + 1:]

def _files_under(rctx, root, top):
    """Every file under `top`, as a path relative to `root`, in sorted order."""
    files = []
    stack = [rctx.path(root + "/" + top)]
    for _ in range(1000000):
        if not stack:
            break
        for entry in stack.pop().readdir():
            if entry.is_dir:
                if not _skipped(entry):
                    stack.append(entry)
            else:
                files.append(_rel(root, entry))
    return sorted(files)

def _normalize(path):
    parts = []
    for part in path.split("/"):
        if part == "..":
            if not parts:
                fail("{} leaves the workspace".format(path))
            parts.pop()
        elif part and part != ".":
            parts.append(part)
    return "/".join(parts)

def _dirname(path):
    return path.rpartition("/")[0]

def _overrides(rctx, root, module_dir):
    """The module directories that `module_dir`'s MODULE.bazel overrides with a local path."""
    found = []
    for line in rctx.read(root + "/" + module_dir + "/MODULE.bazel").splitlines():
        line = line.strip()
        if line.startswith('path = "') and line.endswith('",'):
            found.append(_normalize(module_dir + "/" + line[len('path = "'):-2]))
    return found

def _module_files(rctx, root, module_dir, files):
    """The files of a module: all but the directories of its .bazelignore, which hold other modules."""
    ignored = []
    path = rctx.path(root + "/" + module_dir + "/.bazelignore")
    if path.exists:
        for line in rctx.read(path).splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                ignored.append(module_dir + "/" + line.rstrip("/") + "/")
    prefix = module_dir + "/"
    return [
        f
        for f in files
        if f.startswith(prefix) and not any([f.startswith(i) for i in ignored])
    ]

def _name(path):
    return path[len(RULES) + 1:].replace("/", "_")

def _mirrored(path):
    return path + MIRROR_SUFFIX if path.rpartition("/")[2] in ["BUILD", "BUILD.bazel"] else path

def _workspaces_impl(rctx):
    root = str(rctx.workspace_root)
    rules = rctx.path(root + "/" + RULES)
    if not rules.exists:
        fail("{} is missing".format(rules))
    rctx.watch_tree(rules)
    files = _files_under(rctx, root, RULES)
    present = {f: True for f in files}
    if _PRESET not in present:
        fail("{} is missing".format(_PRESET))

    workspaces = [
        _dirname(f)
        for f in files
        if f.endswith("/MODULE.bazel") and (_dirname(f).endswith("/e2e") or _dirname(_dirname(f)).endswith("/e2e"))
    ]
    if not workspaces:
        fail("found no e2e workspace under {}".format(rules))

    mirrored = {}
    groups = {}
    entries = []
    for workspace in workspaces:
        modules = []
        pending = [workspace]
        for _ in range(100):
            if not pending:
                break
            current = pending.pop()
            if current in modules:
                continue
            modules.append(current)
            for override in _overrides(rctx, root, current):
                if override + "/MODULE.bazel" in present:
                    pending.append(override)
        srcs = ["module_preset"]
        groups["module_preset"] = [_PRESET]
        mirrored[_PRESET] = True
        for module in modules:
            group = "module_" + module.replace("/", "_")
            if group not in groups:
                groups[group] = _files_under(rctx, root, module) if module == workspace else _module_files(rctx, root, module, files)
                for f in groups[group]:
                    mirrored[f] = True
            srcs.append(group)
        entries.append(struct(
            name = _name(workspace),
            path = workspace,
            groups = srcs,
            macos = any([workspace.startswith(p) for p in _MACOS]),
        ))

    for f in mirrored:
        rctx.symlink(root + "/" + f, _mirrored(f))

    build = ["# Generated by the workspaces repository rule.\n"]
    for group, group_files in groups.items():
        build.append('filegroup(\n    name = "{}",\n    srcs = [\n{}    ],\n    testonly = True,\n    visibility = ["//visibility:public"],\n)\n'.format(
            group,
            "".join(['        "{}",\n'.format(_mirrored(f)) for f in group_files]),
        ))
    for entry in entries:
        build.append('filegroup(\n    name = "{}",\n    srcs = [{}],\n    testonly = True,\n    visibility = ["//visibility:public"],\n)\n'.format(
            entry.name,
            ", ".join(['":{}"'.format(g) for g in entry.groups]),
        ))
    rctx.file("BUILD.bazel", "\n".join(build))

    lines = [
        "# Generated by the workspaces repository rule.\n",
        "WORKSPACES = [\n",
    ]
    for entry in sorted(entries, key = lambda e: e.path):
        lines.append('    struct(name = "{}", path = "{}", files = Label("//:{}"), macos = {}),\n'.format(
            entry.name,
            entry.path,
            entry.name,
            "True" if entry.macos else "False",
        ))
    lines.append("]\n")
    rctx.file("workspaces.bzl", "".join(lines))

_workspaces = repository_rule(
    implementation = _workspaces_impl,
    doc = "A mirror of the lib/rules e2e workspaces and the modules they consume.",
)

def _extension_impl(mctx):
    _workspaces(name = "rules_smoke_workspaces")

    # It reads local files only, so the lockfile has nothing to pin.
    return mctx.extension_metadata(reproducible = True)

workspaces = module_extension(
    implementation = _extension_impl,
    doc = "The mirror of the lib/rules e2e workspaces.",
)
