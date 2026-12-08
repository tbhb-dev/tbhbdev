# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""The Go SDK's go command as test data, for analysistest."""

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
