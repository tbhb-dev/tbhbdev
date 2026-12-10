# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""`go_mod_scan_test`: gomodscan over the vendor tree of a Go module."""

load("@bazel_skylib//lib:shell.bzl", "shell")
load("@tbhb_rules//shell:defs.bzl", "SHELL_ATTRS", "SHELL_TOOLCHAINS", "shell_executable")
load(":go_unit.bzl", "SIBLINGS_ATTR", "module_rel", "sibling_dirs")

# Internal: consumers load //:defs.bzl.
visibility(["//", "//private/...", "//tests/..."])

_GO_TOOLCHAIN = "@rules_go//go:toolchain"

def _go_mod_scan_test_impl(ctx):
    # The module directory, as a short-path prefix ("" at the root).
    prefix = ctx.file.go_mod.short_path[:-len("go.mod")]
    siblings = sibling_dirs(prefix, ctx.files.siblings)
    files = [ctx.file.go_mod, ctx.file.go_sum] + ctx.files.siblings + ctx.files.srcs
    rels = {}
    for f in files:
        rel = module_rel(prefix, siblings, f)
        if rel == None:
            fail("{} is not in the module directory {}".format(f.short_path, prefix or "."))
        rels[f] = rel
    roots = [f for f in ctx.files.proxy if f.basename == "go_mod_proxy.root"]
    if len(roots) != 1:
        fail("proxy must be a go_mod_proxy repository's :proxy target")
    manifest = ctx.actions.declare_file(ctx.label.name + ".files")
    ctx.actions.write(manifest, "".join([
        "{}\t{}\n".format(f.short_path, rels[f])
        for f in files
    ]))

    sdk = ctx.toolchains[_GO_TOOLCHAIN].sdk
    gomodscan = ctx.executable._gomodscan
    script = ctx.actions.declare_file(ctx.label.name + ".sh")
    ctx.actions.expand_template(
        template = ctx.file._runner,
        output = script,
        substitutions = {
            "@@GO@@": sdk.go.short_path,
            "@@GOMODSCAN@@": shell.quote(gomodscan.short_path),
            "@@MANIFEST@@": manifest.short_path,
            "@@PROXY@@": shell.quote(roots[0].short_path.rpartition("/")[0]),
        },
        is_executable = True,
    )
    runfiles = ctx.runfiles(
        files = [manifest, sdk.go, sdk.root_file, gomodscan] + files + ctx.files.proxy,
        transitive_files = depset(transitive = [sdk.srcs, sdk.headers, sdk.tools, sdk.libs]),
    ).merge(ctx.attr._gomodscan[DefaultInfo].default_runfiles)
    executable, runfiles = shell_executable(ctx, script, runfiles)
    return [DefaultInfo(executable = executable, runfiles = runfiles)]

_go_mod_scan_test = rule(
    implementation = _go_mod_scan_test_impl,
    test = True,
    attrs = SHELL_ATTRS | {
        "go_mod": attr.label(mandatory = True, allow_single_file = ["go.mod"]),
        "go_sum": attr.label(mandatory = True, allow_single_file = ["go.sum"]),
        "proxy": attr.label(mandatory = True, allow_files = True),
        "siblings": SIBLINGS_ATTR,
        "srcs": attr.label_list(allow_files = True),
        "_gomodscan": attr.label(
            default = Label("@gomodscan_dev//cmd/gomodscan"),
            executable = True,
            cfg = "exec",
        ),
        "_runner": attr.label(
            default = Label("//private:go_mod_scan.sh.tpl"),
            allow_single_file = True,
        ),
    },
    toolchains = [_GO_TOOLCHAIN] + SHELL_TOOLCHAINS,
)

def go_mod_scan_test(name, go_mod, go_sum, proxy, srcs = [], siblings = [], tags = [], **kwargs):
    """Fails when the dependencies of a Go module hold a retracted, deprecated or malicious module.

    The test copies the module (`go_mod`, `go_sum` and `srcs`, laid out
    relative to go.mod's directory), runs the SDK's `go mod vendor` over the
    copy with a fresh module cache and `GOPROXY` set to `proxy`, and scans the
    vendor tree with gomodscan: a module pkg.go.dev marks as retracted at the
    pinned version or deprecated at its latest, or that the OSV registry flags
    as malware. gomodscan exits 1 on a finding and 2 when it could not look a
    module up; both fail the test, and its report is in the test log. The
    scanner is the pinned `gomodscan_dev` module's binary.

    gomodscan asks pkg.go.dev and OSV, so the test is tagged
    `requires-network` and `external` (never cached): a module's status
    changes without any input changing.

    Args:
        name: Target name.
        go_mod: The module's go.mod.
        go_sum: The module's go.sum.
        proxy: A go_mod_proxy repository's `:proxy` target made from this go.sum.
        srcs: The module's Go sources (and embedded files): what vendoring
            reads imports from, and those of its siblings.
        siblings: The go.mod of each sibling module the module `replace`s with `../<name>`.
        tags: More tags.
        **kwargs: Passed to the test rule.
    """
    _go_mod_scan_test(
        name = name,
        go_mod = go_mod,
        go_sum = go_sum,
        proxy = proxy,
        srcs = srcs,
        siblings = siblings,
        tags = ["requires-network", "external"] + tags,
        **kwargs
    )
