# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Runs oapi-codegen with the workspace Go SDK for import formatting."""

def _generate_impl(ctx):
    sdk = ctx.toolchains["@rules_go//go:toolchain"].sdk
    out = ctx.outputs.out
    ctx.actions.run_shell(
        inputs = depset(
            [ctx.file.config, ctx.file.contract, sdk.go, sdk.root_file],
            transitive = [sdk.srcs, sdk.tools, sdk.headers, sdk.libs],
        ),
        tools = [ctx.attr._generator[DefaultInfo].files_to_run],
        outputs = [out],
        arguments = [sdk.go.path, ctx.executable._generator.path, ctx.file.config.path, ctx.file.contract.path, out.path],
        command = """
            set -eu
            export PATH="$PWD/${1%/*}:$PATH"
            export GOCACHE="$PWD/$5.cache" GOPATH="$PWD/$5.gopath"
            export GOWORK=off GOPROXY=off GOTOOLCHAIN=local
            printf '// SPDX-License-Identifier: Apache-2.0\n// Copyright Tony Burns\n\n' >"$5"
            "$2" -config "$3" "$4" >>"$5"
        """,
        mnemonic = "GenerateGoAPIClient",
    )

generate_client = rule(
    implementation = _generate_impl,
    attrs = {
        "config": attr.label(allow_single_file = True, mandatory = True),
        "contract": attr.label(allow_single_file = True, mandatory = True),
        "out": attr.output(mandatory = True),
        "_generator": attr.label(
            cfg = "exec",
            default = "@com_github_oapi_codegen_oapi_codegen_v2//cmd/oapi-codegen",
            executable = True,
        ),
    },
    toolchains = ["@rules_go//go:toolchain"],
)
