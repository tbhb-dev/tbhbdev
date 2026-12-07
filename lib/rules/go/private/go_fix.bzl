# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""`go_fix_test`: `go fix -diff ./...`, offline."""

load("@bazel_skylib//lib:shell.bzl", "shell")
load("@tbhb_rules//shell:defs.bzl", "SHELL_ATTRS", "SHELL_TOOLCHAINS", "shell_executable")
load(":go_srcs.bzl", "GoSrcsInfo", "go_srcs_aspect")
load(":go_unit.bzl", "GO_TOOLCHAIN", "MODULE_ATTRS", "go_module", "sdk_files")

# Internal: consumers load //:defs.bzl.
visibility(["//", "//private/...", "//tests/..."])

def _go_fix_test_impl(ctx):
    if not depset(transitive = [t[GoSrcsInfo].srcs for t in ctx.attr.srcs]).to_list():
        fail("srcs reach no Go source of the main repository")
    module = go_module(ctx, "checked")
    roots = [f for f in ctx.files.proxy if f.basename == "go_mod_proxy.root"]
    proxy_rel = shell.quote(roots[0].short_path.rpartition("/")[0]) if roots else "''"

    sdk = ctx.toolchains[GO_TOOLCHAIN].sdk
    script = ctx.actions.declare_file(ctx.label.name + ".sh")
    ctx.actions.expand_template(
        template = ctx.file._runner,
        output = script,
        substitutions = {
            "@@GO@@": sdk.go.short_path,
            "@@MANIFEST@@": module.manifest.short_path,
            "@@PROXY@@": proxy_rel,
        },
        is_executable = True,
    )
    runfiles = ctx.runfiles(
        files = [module.manifest] + module.files + ctx.files.proxy,
        transitive_files = sdk_files(ctx),
    )
    executable, runfiles = shell_executable(ctx, script, runfiles)
    return [DefaultInfo(executable = executable, runfiles = runfiles)]

go_fix_test = rule(
    implementation = _go_fix_test_impl,
    test = True,
    doc = """Fails when `go fix -diff ./...` reports a suggested modernization.

The test copies the module (`go_mod`, optional `go_sum`, `data`, `siblings`,
and the main-repository Go sources `srcs` reach through `deps` and `embed`)
into a scratch tree and runs the SDK's `go fix -diff ./...` offline.""",
    attrs = SHELL_ATTRS | MODULE_ATTRS | {
        "srcs": attr.label_list(
            aspects = [go_srcs_aspect],
            mandatory = True,
            doc = "go_library, go_binary and go_test targets of the module: every package to check.",
        ),
        "_runner": attr.label(
            default = Label("//private:go_fix_test.sh.tpl"),
            allow_single_file = True,
        ),
    },
    toolchains = [GO_TOOLCHAIN] + SHELL_TOOLCHAINS,
)
