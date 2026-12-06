# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Provides the factory package paths to the visibility test."""

def _package_inventory_impl(ctx):
    root = ctx.workspace_root.get_child("factory").realpath
    pending = [("factory", root)]
    packages = []

    # Starlark traversal uses a bounded work list in place of recursion.
    for _ in range(1000000):
        if not pending:
            break
        package_path, directory = pending.pop()
        has_build_file = False
        for entry in directory.readdir(watch = "yes"):
            if entry.is_dir:
                # Keep the walk inside the factory source tree and avoid cycles.
                if entry == entry.realpath:
                    pending.append((package_path + "/" + entry.basename, entry))
            elif entry.basename in ("BUILD", "BUILD.bazel"):
                has_build_file = True
        if has_build_file:
            packages.append(package_path)
    if pending:
        fail("factory package inventory exceeded the directory limit")

    ctx.file("packages.txt", "\n".join(sorted(packages)) + "\n", executable = False)
    ctx.file("BUILD.bazel", 'exports_files(["packages.txt"])\n', executable = False)

package_inventory = repository_rule(
    implementation = _package_inventory_impl,
    local = True,
)
