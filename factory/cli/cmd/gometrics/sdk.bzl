# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""The Go SDK's go command as test data, for go/packages."""

_TOOLCHAIN = "@rules_go//go:toolchain"

def _go_command_impl(ctx):
    sdk = ctx.toolchains[_TOOLCHAIN].sdk
    files = depset(transitive = [sdk.headers, sdk.srcs, sdk.libs, sdk.tools])
    return [DefaultInfo(
        files = depset([sdk.go]),
        runfiles = ctx.runfiles([sdk.go], transitive_files = files),
    )]

go_command = rule(
    implementation = _go_command_impl,
    toolchains = [_TOOLCHAIN],
    doc = "The go command of the resolved toolchain with the files it needs.",
)

def _go_tool_impl(ctx):
    sdk = ctx.toolchains[_TOOLCHAIN].sdk
    go = ctx.actions.declare_file(ctx.label.name + "/go")
    ctx.actions.symlink(output = go, target_file = sdk.go)
    files = depset(ctx.files.proxy, transitive = [sdk.headers, sdk.srcs, sdk.libs, sdk.tools])
    return [DefaultInfo(
        executable = go,
        runfiles = ctx.runfiles([sdk.go, go], transitive_files = files),
    )]

go_tool = rule(
    implementation = _go_tool_impl,
    executable = True,
    attrs = {
        "proxy": attr.label(allow_files = True),
    },
    toolchains = [_TOOLCHAIN],
    doc = "An executable go command for path_tools.",
)
