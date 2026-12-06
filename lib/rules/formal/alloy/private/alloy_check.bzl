# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Run each check and run command of an Alloy model against a declared result."""

load("@bazel_skylib//lib:shell.bzl", "shell")
load("@tbhb_rules//shell:defs.bzl", "SHELL_ATTRS", "SHELL_TOOLCHAINS", "shell_executable")

visibility(["//"])

def _java(ctx):
    # Run the actual launcher beside its runtime libraries, rather than the
    # hub symlink. Keep the entire runtime in action inputs and runfiles.
    files = ctx.attr._jre[DefaultInfo].default_runfiles.files.to_list()
    for file in files:
        if file.basename == "java" and file.dirname.endswith("/bin"):
            return file, files
    fail("the JRE hub must include bin/java and its runtime tree")

def _check_impl(ctx):
    java, runtime = _java(ctx)
    sources = [ctx.file.model] + ctx.files.modules
    script = ctx.actions.declare_file(ctx.label.name + ".sh")
    arguments = [
        ctx.executable._runner.short_path,
        java.short_path,
        ctx.file._jar.short_path,
        ctx.file.model.short_path,
        " ".join([module.short_path for module in ctx.files.modules]),
    ] + [name + "=" + result for name, result in sorted(ctx.attr.expect.items())]
    ctx.actions.write(
        output = script,
        content = "#!/usr/bin/env bash\nset -euo pipefail\nexec " + " ".join([shell.quote(word) for word in arguments]) + "\n",
        is_executable = True,
    )
    runfiles = ctx.runfiles(files = sources + [ctx.file._jar] + runtime).merge(ctx.attr._runner[DefaultInfo].default_runfiles)
    executable, runfiles = shell_executable(ctx, script, runfiles)
    return [DefaultInfo(executable = executable, runfiles = runfiles)]

_alloy_check_test = rule(
    implementation = _check_impl,
    test = True,
    toolchains = SHELL_TOOLCHAINS,
    attrs = SHELL_ATTRS | {
        "expect": attr.string_dict(mandatory = True),
        "model": attr.label(allow_single_file = [".als"], mandatory = True),
        "modules": attr.label_list(allow_files = [".als"]),
        "_jar": attr.label(default = Label("@tbhb_rules_alloy_dist//:alloy"), allow_single_file = True, cfg = "exec"),
        "_jre": attr.label(default = Label("@tbhb_rules_jre//:java"), executable = True, cfg = "exec"),
        "_runner": attr.label(default = Label("//private:runner"), executable = True, cfg = "exec"),
    },
)

def alloy_check_test(name, model, expect, modules = [], **kwargs):
    """Runs every `check` and `run` command of an Alloy model, as a test.

    Alloy 6.2.0 runs from the pinned distribution jar on the pinned JRE. The
    test maps each command name to the result Alloy must report:

    | Command | `SAT`                      | `UNSAT`                        |
    | ------- | -------------------------- | ------------------------------ |
    | `check` | a counterexample was found | the assertion holds in scope   |
    | `run`   | an instance was found      | no instance exists in scope    |

    The test fails when a command reports another result, when `expect`
    names a command the model does not have, and when the model has a
    command `expect` leaves out. A check expected `UNSAT` therefore fails as
    soon as Alloy finds an instance. Alloy calls an unnamed `run` `run$N`, so
    name every `run` you declare.

    Args:
        name: Test name.
        model: The root `.als` file.
        expect: A dict from each command name to "SAT" or "UNSAT".
        modules: Other `.als` files the model opens. They are found by file
            name, beside `model`.
        **kwargs: Common test attributes, including tags and visibility.
    """
    for command, result in expect.items():
        if result not in ["SAT", "UNSAT"]:
            fail("expect[\"%s\"] must be \"SAT\" or \"UNSAT\", not \"%s\"" % (command, result))
    _alloy_check_test(
        name = name,
        model = model,
        modules = modules,
        expect = expect,
        target_compatible_with = kwargs.pop("target_compatible_with", []) + select({
            "@platforms//os:linux": [],
            "@platforms//os:macos": [],
            "//conditions:default": ["@platforms//:incompatible"],
        }) + select({
            "@platforms//cpu:arm64": [],
            "@platforms//cpu:x86_64": [],
            "//conditions:default": ["@platforms//:incompatible"],
        }),
        **kwargs
    )
