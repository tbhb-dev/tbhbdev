# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Connect Gazelle's per-file test rules to pytest's module entry point."""

load("@rules_python//python:defs.bzl", "py_library", "py_test")

_TEST_ROOT = "factory/cli/tests"

# Nested packages that may tag a target "io"; test_bazel_test_setup reads each BUILD file.
IO_PACKAGES = [
    _TEST_ROOT + "/unit",
    _TEST_ROOT + "/unit/agent",
    _TEST_ROOT + "/unit/content",
    _TEST_ROOT + "/unit/gh_app",
    _TEST_ROOT + "/unit/pull_request",
    _TEST_ROOT + "/unit/testing",
]

# Tag a target "io" while it still fails with the I/O guard on; the tagged labels
# in any package under this root may only shrink (see io_test_baseline.txt).
# Tag it "imported" when other tests import it. Live and I/O filenames are recognized separately.

def cli_py_test(name, srcs, deps = [], data = [], extra_deps = [], pyi_deps = [], path_tools = [], tags = [], imports = ["."], env = {}, **kwargs):
    """Run pytest on this file, and expose importable test helpers separately.

    Args:
        name: Bazel test name.
        srcs: Test source from Gazelle.
        deps: Runtime imports from Gazelle.
        data: Non-Python test inputs.
        extra_deps: Imports used by subprocesses or package initializers.
        pyi_deps: Type-only imports from Gazelle.
        path_tools: Tools this test finds on PATH, in addition to CUE.
        tags: Additional tags for the pytest target: "io" and "imported" record its I/O and import status.
        imports: Python import roots relative to the test package.
        env: Additional environment variables for pytest.
        **kwargs: Additional py_test attributes.
    """
    _ = pyi_deps
    deps = deps + extra_deps
    package = native.package_name()
    filename = srcs[0]
    if "io" in tags and package != _TEST_ROOT and package not in IO_PACKAGES:
        fail("Add %s to IO_PACKAGES so the io baseline check reads its BUILD file." % package)
    if package in IO_PACKAGES and not native.existing_rule("io_build_file"):
        native.filegroup(
            name = "io_build_file",
            srcs = ["BUILD.bazel"],
            visibility = [
                "//" + _TEST_ROOT + ":__pkg__",
                "//" + _TEST_ROOT + "/unit/testing:__pkg__",
            ],
        )
    io_test = (
        (package + "/").startswith(_TEST_ROOT + "/integration/") or
        "io" in tags or
        filename.endswith("_io.py") or
        "_live" in filename
    )
    tags = tags + ([] if "io" in tags else ["io"] if io_test else ["block-network"])
    if "imported" in tags:
        # Rules that precompile the same source must share execution requirements.
        py_library(
            name = name + "_support",
            srcs = srcs,
            data = data,
            deps = deps,
            tags = tags,
            visibility = ["//factory/cli/tests:__subpackages__"],
        )

    tools = ["@cue_test_tool//:cue"] + path_tools
    env = {
        "PYTHONFAULTHANDLER": "1",
    } | env | {
        "CLI_TEST_TOOLS": " ".join(["$(rootpath %s)" % tool for tool in tools]),
    }
    py_test(
        name = name,
        srcs = srcs,
        args = [
            "-c",
            "factory/cli/pyproject.toml",
            "-p",
            "no:cacheprovider",
            "-p",
            "tbhbdev.testing.plugins.bazel_test_setup",
            "-o",
            "faulthandler_timeout=45",
            "-o",
            "faulthandler_exit_on_timeout=true",
            # Raw branch arcs for //factory/cli:coverage. They live in the
            # target, not on the command line, so every run has one action key.
            "--cov=tbhbdev",
            "--cov-config=pyproject.toml",
            "--cov-branch",
            "--cov-report=",
            "--cov-fail-under=0",
        ] + ([] if io_test else ["-p", "tbhbdev.testing.plugins.bazel_test_io"]) + [
            package + "/" + filename,
        ],
        data = data + tools + ["//factory/cli:pyproject.toml"],
        deps = deps + ["//factory/cli/src/tbhbdev/testing/plugins:bazel_test_setup", "//" + _TEST_ROOT + ":sitecustomize", "@cli_pip//pytest_cov"] + ([] if io_test else ["//factory/cli/src/tbhbdev/testing/plugins:bazel_test_io"]),
        env = env,
        imports = imports,
        legacy_create_init = False,
        main_module = "pytest",
        tags = tags,
        **kwargs
    )
