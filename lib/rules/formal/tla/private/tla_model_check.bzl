# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Run the TLC model checker on a TLA+ specification and check how it ends."""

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

def _model_check_impl(ctx):
    java, runtime = _java(ctx)
    sources = [ctx.file.spec, ctx.file.config] + ctx.files.modules
    script = ctx.actions.declare_file(ctx.label.name + ".sh")
    arguments = [
        ctx.executable._runner.short_path,
        java.short_path,
        ctx.file._jar.short_path,
        ctx.attr.expect,
        ctx.attr.violates,
        ctx.file.config.short_path,
        ctx.file.spec.short_path,
        ctx.attr.distinct_states,
        ctx.attr.depth,
    ] + [module.short_path for module in ctx.files.modules]
    ctx.actions.write(
        output = script,
        content = "#!/usr/bin/env bash\nset -euo pipefail\nexec " + " ".join([shell.quote(word) for word in arguments]) + "\n",
        is_executable = True,
    )
    runfiles = ctx.runfiles(files = sources + [ctx.file._jar] + runtime).merge(ctx.attr._runner[DefaultInfo].default_runfiles)
    executable, runfiles = shell_executable(ctx, script, runfiles)
    return [DefaultInfo(executable = executable, runfiles = runfiles)]

_tla_model_check_test = rule(
    implementation = _model_check_impl,
    test = True,
    toolchains = SHELL_TOOLCHAINS,
    attrs = SHELL_ATTRS | {
        "config": attr.label(allow_single_file = [".cfg"], mandatory = True),
        "depth": attr.string(),
        "distinct_states": attr.string(),
        "expect": attr.string(mandatory = True, values = ["ok", "invariant", "property"]),
        "modules": attr.label_list(allow_files = [".tla"]),
        "spec": attr.label(allow_single_file = [".tla"], mandatory = True),
        "violates": attr.string(),
        "_jar": attr.label(default = Label("@tbhb_rules_tla2tools//:tla2tools"), allow_single_file = True, cfg = "exec"),
        "_jre": attr.label(default = Label("@tbhb_rules_jre//:java"), executable = True, cfg = "exec"),
        "_runner": attr.label(default = Label("//private:runner"), executable = True, cfg = "exec"),
    },
)

def tla_model_check_test(name, spec, config, modules = [], expect = "ok", violates = None, distinct_states = None, depth = None, **kwargs):
    """Runs TLC on one configuration of a TLA+ specification, as a test.

    TLC runs from the pinned tla2tools.jar on the pinned JRE, with deadlock
    checking off (`-deadlock`), `-workers auto`, and its state directory
    under `TEST_TMPDIR`. The test passes when TLC exits as `expect` says:

    | `expect`      | TLC exit status | Meaning                          |
    | ------------- | --------------- | -------------------------------- |
    | `"ok"`        | 0               | the model holds                  |
    | `"invariant"` | 12              | an invariant is violated         |
    | `"property"`  | 13              | a temporal property is violated  |

    Any other exit, or a different one, fails the test and prints TLC's
    output. With `violates`, the output must also name what failed
    (`Invariant <name> is violated` or `Temporal property <name> was
    violated`), so a seeded configuration passes only on its own
    counterexample.

    With `distinct_states` or `depth`, a passing model must also report
    exactly those numbers in TLC's final summary (`N distinct states found`
    and `The depth of the complete state graph search is N`). Both need
    `expect = "ok"`: a violation stops TLC before it has a complete state
    graph.

    One target checks one configuration. Targets run on Linux and macOS, on
    x86_64 and arm64: the platforms the pinned JRE covers.

    Args:
        name: Test name.
        spec: The root `.tla` file.
        config: The `.cfg` file TLC reads.
        modules: Other `.tla` files the specification extends. They are
            found by file name, beside `spec`.
        expect: "ok", "invariant" or "property".
        violates: The invariant or property that must be reported violated.
            Not allowed with expect = "ok".
        distinct_states: The number of distinct states TLC must report.
            Only with expect = "ok".
        depth: The search depth TLC must report. Only with expect = "ok".
        **kwargs: Common test attributes, including tags and visibility.
    """
    if violates and expect == "ok":
        fail("violates needs expect = \"invariant\" or \"property\": a model that holds reports no violation")
    if (distinct_states != None or depth != None) and expect != "ok":
        fail("distinct_states and depth need expect = \"ok\": a violation stops TLC before it has a complete state graph")
    _tla_model_check_test(
        name = name,
        distinct_states = str(distinct_states) if distinct_states != None else "",
        depth = str(depth) if depth != None else "",
        spec = spec,
        config = config,
        modules = modules,
        expect = expect,
        violates = violates or "",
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
