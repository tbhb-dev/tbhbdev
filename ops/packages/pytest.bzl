# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Run a Gazelle-generated Python test suite with pytest."""

load("@rules_python//python:defs.bzl", "py_test")

def ops_py_test(name, data = [], deps = [], paths = None, tags = [], block_io = False, **kwargs):
    """Run the suite with the pytest configuration of its Python distribution.

    Args:
        name: Bazel test name.
        data: Non-Python fixtures for the suite.
        deps: Python library dependencies.
        paths: Package-relative test files. Defaults to the whole package.
        tags: Additional Bazel test tags.
        block_io: Load the ops unit test I/O block before conftest collection.
        **kwargs: Additional py_test attributes.
    """
    package = native.package_name()
    project = package.split("/tests")[0]
    test_paths = [package + "/" + path for path in paths] if paths != None else [package]
    io_args = ["-p", "tbhbops.testing.bazel_test_io"] if block_io else []
    io_deps = ["//ops/packages/tbhbops/src/tbhbops/testing:bazel_test_io"] if block_io else []
    io_tags = ["block-network"] if block_io else []
    py_test(
        name = name,
        args = ["-c", project + "/pyproject.toml", "-p", "no:cacheprovider"] + io_args + test_paths,
        data = data + ["//ops/packages:" + project.removeprefix("ops/packages/") + "/pyproject.toml"],
        deps = deps + io_deps + [
            "@cli_pip//pyfakefs",
            "@cli_pip//pytest_mock",
            "@cli_pip//time_machine",
        ],
        legacy_create_init = False,
        main_module = "pytest",
        tags = tags + io_tags,
        **kwargs
    )
