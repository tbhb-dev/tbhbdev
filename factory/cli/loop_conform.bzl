# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""A Bazel test that runs `tbhbdev factory loop conform` for one loop."""

def _loop_conform_test_impl(ctx):
    command = [ctx.executable.command.short_path, "factory", "loop", "conform", ctx.attr.loop, "--kit", ctx.attr.kit]
    for version in ctx.attr.running:
        command += ["--running", version]
    for check in ctx.attr.allow_skip:
        command += ["--allow-skip", check]
    script = ctx.actions.declare_file(ctx.label.name + ".sh")

    # The test exits with the command's own exit code, so any non-zero code fails it.
    ctx.actions.write(
        script,
        "#!/bin/bash\nexec " + " ".join([_quote(word) for word in command]) + "\n",
        is_executable = True,
    )
    runfiles = ctx.runfiles(files = ctx.files.data).merge(ctx.attr.command[DefaultInfo].default_runfiles)
    return [DefaultInfo(executable = script, runfiles = runfiles)]

def _quote(word):
    return "'" + word.replace("'", "'\\''") + "'"

_loop_conform_test = rule(
    implementation = _loop_conform_test_impl,
    test = True,
    attrs = {
        "allow_skip": attr.string_list(),
        "command": attr.label(
            cfg = "target",
            default = "//factory/cli/src/tbhbdev:tbhbdev_bin",
            executable = True,
        ),
        "data": attr.label_list(allow_files = True),
        "kit": attr.string(mandatory = True),
        "loop": attr.string(mandatory = True),
        "running": attr.string_list(),
    },
)

def loop_conform_test(name, loop, kit, data, running = [], allow_skip = [], **kwargs):
    """Fail unless `loop conform` exits 0 for one loop.

    Args:
        name: Target name.
        loop: The loop's path, relative to the workspace root.
        kit: The loop's model kit directory, relative to the workspace root.
        data: Files of the loop and its kit.
        running: Each `NAME=VERSION` the loop runs, checked against the kit README.
        allow_skip: Each MUST check ID whose SKIP does not fail the run.
        **kwargs: Other test attributes, such as `command`, `tags` and `size`.
    """
    _loop_conform_test(
        name = name,
        loop = loop,
        kit = kit,
        data = data,
        running = running,
        allow_skip = allow_skip,
        **kwargs
    )
