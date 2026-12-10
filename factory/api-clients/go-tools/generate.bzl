# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Run the pinned Go generator with a checkout-independent module cache."""

_GO_TOOLCHAIN = "@rules_go//go:toolchain"

def _generate_impl(ctx):
    sdk = ctx.toolchains[_GO_TOOLCHAIN].sdk
    archives = ctx.files.modules
    output = ctx.actions.declare_file("rendered_client.go.txt")
    ctx.actions.run_shell(
        outputs = [output],
        inputs = depset(
            archives + [ctx.file.config, ctx.file.contract, ctx.file.go_mod, ctx.file.go_sum, sdk.go, sdk.root_file],
            transitive = [sdk.headers, sdk.libs, sdk.srcs, sdk.tools],
        ),
        arguments = [
            sdk.go.path,
            ctx.file.config.path,
            ctx.file.contract.path,
            ctx.file.go_mod.path,
            ctx.file.go_sum.path,
            output.path,
        ] + [archive.path for archive in archives],
        command = """
set -euo pipefail
go="$PWD/$1" config="$PWD/$2" contract="$PWD/$3" output="$6"
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
cp "$4" "$5" "$scratch"
shift 6
for archive; do
    module=${archive#*/proxy/}
    file="$scratch/proxy/$module"
    version=${module##*/}
    version=${version%.zip}
    mkdir -p "${file%/*}"
    ln -s "$PWD/$archive" "$file"
    unzip -p "$archive" "${module%/@v/*}@$version/go.mod" >"${file%.zip}.mod"
    printf '{"Version":"%s"}\\n' "$version" >"${file%.zip}.info"
done
export CGO_ENABLED=0 GOWORK=off GOENV=off GOTOOLCHAIN=local GOSUMDB=off GOFLAGS=-modcacherw
export GOPROXY="file://$scratch/proxy" GOCACHE="$scratch/cache" GOMODCACHE="$scratch/mod"
# Consumers define the interfaces they need. Keep the concrete generated clients.
generator="$scratch/proxy/github.com/oapi-codegen/oapi-codegen/v2/@v"
unzip -p "$generator"/*.zip '*/pkg/codegen/templates/client.tmpl' |
    sed '/^\\/\\/ The interface specification for the client above\\./,/^}$/d' >"$scratch/client.tmpl"
unzip -p "$generator"/*.zip '*/pkg/codegen/templates/client-with-responses.tmpl' |
    sed -e '/^\\/\\/ ClientWithResponsesInterface is/,/^}$/d' \
        -e 's/^    ClientInterface$/    *Client/' \
        -e 's/builds on ClientInterface/builds on Client/' >"$scratch/client-with-responses.tmpl"
"$go" -C "$scratch" tool oapi-codegen -config "$config" "$contract" >"$output"
""",
        mnemonic = "GenerateGoAPIClient",
    )
    return [DefaultInfo(files = depset([output]))]

generate_client = rule(
    implementation = _generate_impl,
    attrs = {
        "config": attr.label(mandatory = True, allow_single_file = [".yaml"]),
        "contract": attr.label(mandatory = True, allow_single_file = [".yaml"]),
        "go_mod": attr.label(mandatory = True, allow_single_file = True),
        "go_sum": attr.label(mandatory = True, allow_single_file = True),
        "modules": attr.label(mandatory = True),
    },
    doc = "Generate the Go client from the contract with the pinned SDK and module archives.",
    toolchains = [_GO_TOOLCHAIN],
)
