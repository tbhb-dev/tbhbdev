# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Run the pinned Go generator with a checkout-independent module cache."""

_GO_TOOLCHAIN = "@rules_go//go:toolchain"

def _generate_impl(ctx):
    sdk = ctx.toolchains[_GO_TOOLCHAIN].sdk
    proxy_files = ctx.files.proxy
    proxy_root = proxy_files[0].path.partition("/proxy/")[0] + "/proxy"
    output = ctx.actions.declare_file("rendered_client.go.txt")
    ctx.actions.run_shell(
        outputs = [output],
        inputs = depset(
            proxy_files + [ctx.file.config, ctx.file.contract, ctx.file.go_mod, ctx.file.go_sum, sdk.go, sdk.root_file],
            transitive = [sdk.headers, sdk.libs, sdk.srcs, sdk.tools],
        ),
        arguments = [
            sdk.go.path,
            ctx.file.config.path,
            ctx.file.contract.path,
            ctx.file.go_mod.path,
            ctx.file.go_sum.path,
            output.path,
            proxy_root,
        ],
        command = """
set -euo pipefail
go="$PWD/$1" config="$PWD/$2" contract="$PWD/$3" output="$6"
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
cp "$4" "$5" "$scratch"
export CGO_ENABLED=0 GOWORK=off GOENV=off GOTOOLCHAIN=local GOSUMDB=off GOFLAGS=-modcacherw
export GOPROXY="file://$PWD/$7" GOCACHE="$scratch/cache" GOMODCACHE="$scratch/mod"
generator=github.com/oapi-codegen/oapi-codegen/v2
"$go" -C "$scratch" mod download "$generator"
templates=$("$go" -C "$scratch" list -m -f '{{.Dir}}' "$generator")/pkg/codegen/templates
# Consumers define the interfaces they need. Keep the concrete generated clients.
sed '/^\\/\\/ The interface specification for the client above\\./,/^}$/d' \\
    "$templates/client.tmpl" >"$scratch/client.tmpl"
sed -e '/^\\/\\/ ClientWithResponsesInterface is/,/^}$/d' \\
    -e 's/^    ClientInterface$/    *Client/' \\
    -e 's/builds on ClientInterface/builds on Client/' \\
    "$templates/client-with-responses.tmpl" >"$scratch/client-with-responses.tmpl"
"$go" -C "$scratch" tool oapi-codegen -config "$config" "$contract" >"$scratch/raw.go"
# Newer generators encode bodies and decode responses with the oapi-codegen runtime. The client keeps
# encoding/json so it stays free of third-party imports.
awk '
/^\\t"github.com\\/oapi-codegen\\/runtime"$/ { drop = 1; next }
{
    if (pending) {
        if (!(drop && $0 == ")")) print ""
        pending = 0
    }
    if ($0 == "") { pending = 1; next }
    gsub(/runtime\\.JSONUnmarshal/, "json.Unmarshal")
    gsub(/runtime\\.JSONMarshal/, "json.Marshal")
    print
    if ($0 ~ /^\\t"context"$/) print "\\t\\"encoding/json\\""
}
END { if (pending) print "" }
' "$scratch/raw.go" >"$output"
if grep -q 'oapi-codegen/runtime' "$output"; then
    echo "generated client still imports the oapi-codegen runtime" >&2
    exit 1
fi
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
        "proxy": attr.label(mandatory = True, doc = "The api_client_go_modules repository's :proxy target."),
    },
    doc = "Generate the Go client from the contract with the pinned SDK and offline module proxy.",
    toolchains = [_GO_TOOLCHAIN],
)
