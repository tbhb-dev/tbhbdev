# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Go build macros with a per-package test time cap."""

load("@rules_go//go:def.bzl", _go_binary = "go_binary", _go_library = "go_library", _go_test = "go_test")

go_binary = _go_binary
go_library = _go_library

def go_test(name, size = "small", timeout = "short", **kwargs):
    """Runs rules_go tests with race detection and a default 60s time cap."""
    _go_test(name = name, size = size, timeout = timeout, race = "on", **kwargs)

def go_sibling_pin_test(
        name,
        go_mod,
        go_sum,
        manifest = "//factory:sibling-tags.manifest",
        release = False,
        size = "small",
        timeout = "short"):
    """Checks sibling module pins in go.mod and go.sum against the tag manifest.

    Args:
      name: Name of the generated test target.
      go_mod: Label of the consumer module's go.mod.
      go_sum: Label of the consumer module's go.sum.
      manifest: Label of the generated sibling tag manifest.
      release: Whether to fail on untagged sibling release source changes.
      size: Bazel test size attribute.
      timeout: Bazel test timeout attribute.
    """
    args = [
        "-manifest",
        "$(rootpath " + manifest + ")",
        "-gomod",
        "$(rootpath " + go_mod + ")",
        "-gosum",
        "$(rootpath " + go_sum + ")",
    ]
    if release:
        args.append("-release")
    go_test(
        name = name,
        size = size,
        timeout = timeout,
        rundir = ".",
        srcs = ["//factory/cli/internal/siblingpin:pin_check_test.go"],
        args = args,
        data = [manifest, go_mod, go_sum],
        deps = ["//factory/cli/internal/siblingpin"],
    )
