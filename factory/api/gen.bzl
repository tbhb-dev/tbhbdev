# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""A fresh run of oapi-codegen over the contract."""

_GO_TOOLCHAIN = "@rules_go//go:toolchain"

def _oapi_codegen_impl(ctx):
    sdk = ctx.toolchains[_GO_TOOLCHAIN].sdk
    out = ctx.actions.declare_file(ctx.label.name + ".go")

    # oapi-codegen formats its output with the go command.
    ctx.actions.run_shell(
        outputs = [out],
        inputs = depset(
            [ctx.file.contract, ctx.file.config, ctx.file._go_mod, sdk.go, sdk.root_file],
            transitive = [sdk.srcs, sdk.headers, sdk.tools, sdk.libs],
        ),
        tools = [ctx.executable._codegen],
        command = """
root="$PWD"
cd "$(dirname "$7")"
PATH="$root/$(dirname "$1"):$PATH" GOROOT="$root/$(dirname "$2")" GOWORK=off \
    "$root/$3" -config "$root/$4" -o "$root/$5" "$root/$6"
""",
        arguments = [
            sdk.go.path,
            sdk.root_file.path,
            ctx.executable._codegen.path,
            ctx.file.config.path,
            out.path,
            ctx.file.contract.path,
            ctx.file._go_mod.path,
        ],
        mnemonic = "OapiCodegen",
    )
    return [DefaultInfo(files = depset([out]))]

oapi_codegen = rule(
    implementation = _oapi_codegen_impl,
    attrs = {
        "config": attr.label(allow_single_file = True, mandatory = True),
        "contract": attr.label(allow_single_file = True, mandatory = True),
        "_codegen": attr.label(
            default = Label("@com_github_oapi_codegen_oapi_codegen_v2//cmd/oapi-codegen"),
            executable = True,
            cfg = "exec",
        ),
        "_go_mod": attr.label(
            default = Label("//factory/api:go.mod"),
            allow_single_file = True,
        ),
    },
    toolchains = [_GO_TOOLCHAIN],
)
