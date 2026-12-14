# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Fetch the pinned @anthropic-ai/sandbox-runtime npm release for tests."""

_BAZEL_FILES = [
    "BUILD",
    "BUILD.bazel",
    "WORKSPACE",
    "WORKSPACE.bazel",
    "MODULE.bazel",
    "REPO.bazel",
]

_BUILD = """\
filegroup(
    name = "files",
    srcs = glob(["node_modules/**"], allow_empty = False),
    visibility = ["//visibility:public"],
)

exports_files(
    [
        "node_modules/@anthropic-ai/sandbox-runtime/dist/cli.js",
        "node_modules/@anthropic-ai/sandbox-runtime/dist/sandbox/linux-sandbox-utils.js",
    ],
    visibility = ["//visibility:public"],
)
"""

def _prune(rctx, root):
    pending = [root]
    for _ in range(1000000):
        if not pending:
            return
        directory = pending.pop()
        for child in directory.readdir():
            if child.is_dir:
                pending.append(child)
            elif child.basename in _BAZEL_FILES:
                rctx.delete(child)
    fail("{}: too many directories to prune".format(root))

def _srt_test_tool_impl(rctx):
    manifest = json.decode(rctx.read(rctx.attr._package_json))
    lock = json.decode(rctx.read(rctx.attr._package_lock))
    expected_version = manifest["dependencies"]["@anthropic-ai/sandbox-runtime"]
    packages = lock.get("packages", {})
    srt_entry = packages.get("node_modules/@anthropic-ai/sandbox-runtime")
    if srt_entry == None or srt_entry.get("version") != expected_version:
        fail("package-lock.json does not lock @anthropic-ai/sandbox-runtime {}".format(expected_version))
    for pkg_path, meta in sorted(packages.items()):
        if not pkg_path.startswith("node_modules/"):
            continue
        rctx.download_and_extract(
            url = meta["resolved"],
            integrity = meta["integrity"],
            output = pkg_path,
            stripPrefix = "package",
            type = "tar.gz",
        )
    _prune(rctx, rctx.path("node_modules"))
    rctx.file("BUILD.bazel", _BUILD, executable = False)
    return rctx.repo_metadata(reproducible = True)

srt_test_tool = repository_rule(
    implementation = _srt_test_tool_impl,
    attrs = {
        "_package_json": attr.label(default = Label("//ops/ansible:roles/sandbox_runtime/files/package.json")),
        "_package_lock": attr.label(default = Label("//ops/ansible:roles/sandbox_runtime/files/package-lock.json")),
    },
)
