# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Public API of tbhb_rules_typescript."""

load("@aspect_rules_js//js:defs.bzl", "js_run_binary")
load("@bazel_lib//lib:copy_to_directory.bzl", "copy_to_directory")
load(
    "//private:checks.bzl",
    _biome_test = "biome_test",
    _depcruise_test = "depcruise_test",
    _eslint_test = "eslint_test",
    _knip_test = "knip_test",
    _pnpm_audit_test = "pnpm_audit_test",
    _stryker_test = "stryker_test",
    _tsc_test = "tsc_test",
    _vitest_test = "vitest_test",
)

biome_test = _biome_test
depcruise_test = _depcruise_test
eslint_test = _eslint_test
knip_test = _knip_test
pnpm_audit_test = _pnpm_audit_test
stryker_test = _stryker_test
tsc_test = _tsc_test
vitest_test = _vitest_test

def vite_build(name, srcs, node_modules, tool, **kwargs):
    """Builds a static app with the consumer's Vite.

    Args:
        name: Target name and output directory.
        srcs: App sources, assets, package manifest and build configs.
        node_modules: The app's linked npm dependencies from its lockfile.
        tool: The consumer's Vite executable.
        **kwargs: Passed to js_run_binary.
    """

    # Vite reads tsconfig.json, so its `"extends": "@tbhb/tsconfig/browser.json"`
    # must resolve in the app's node_modules, as it does under the launcher.
    tsconfig = name + "_tsconfig"
    copy_to_directory(
        name = tsconfig,
        srcs = [Label("//:launcher_data")],
        include_external_repositories = ["*"],
        include_srcs_patterns = ["**/tsconfig/*.json"],
        replace_prefixes = {"tsconfig": ""},
        out = "node_modules/@tbhb/tsconfig",
    )
    js_run_binary(
        name = name,
        srcs = srcs + [node_modules, ":" + tsconfig],
        args = ["build", "--outDir", name],
        chdir = native.package_name(),
        out_dirs = [name],
        tool = tool,
        **kwargs
    )
