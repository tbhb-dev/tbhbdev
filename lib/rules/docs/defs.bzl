# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Bazel macros for checking standards and arc42 documentation pages."""

load("//lint:defs.bzl", "tree_check_test")
load("//runtime:defs.bzl", "python_tool")

def _docs_check(name, srcs, kind, tool_args, **kwargs):
    python_tool(
        name = name + ".tool",
        main = Label("//docs:check_docs.py"),
        data = [Label("//docs/schemas:docs.cue")],
        python_env = Label("@tbhb_rules_python_runtime//:env"),
        tags = ["manual"],
        testonly = True,
        visibility = ["//visibility:private"],
    )
    tree_check_test(
        name = name,
        srcs = srcs,
        path_tools = [Label("@tbhb_rules_cue//:cue")],
        tool = ":" + name + ".tool",
        tool_args = ["--kind", kind, "--require-cue"] + tool_args,
        **kwargs
    )

def standards_docs(name, srcs, **kwargs):
    """Checks standard documentation pages against the shared CUE schema."""
    _docs_check(name, srcs, "standard", [], **kwargs)

def arc42_docs(name, srcs, require_all_sections = True, **kwargs):
    """Checks arc42 architecture pages against the shared CUE schema."""
    flag = "--require-all-sections" if require_all_sections else "--no-require-all-sections"
    _docs_check(name, srcs, "arc42", [flag], **kwargs)
