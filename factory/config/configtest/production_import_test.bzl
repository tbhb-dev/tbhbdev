# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Verify that a production Go library cannot use configuration fixtures."""

load("@rules_testing//lib:analysis_test.bzl", "analysis_test")
load("@rules_testing//lib:truth.bzl", "matching")

def _production_import_rejected(env, target):
    env.expect.that_target(target).failures().contains_predicate(
        matching.str_matches("*non-test target*depends on testonly target*"),
    )

def production_import_test(name, target):
    """Checks that the production target fails the Bazel test-only boundary."""
    analysis_test(
        name = name,
        impl = _production_import_rejected,
        target = target,
        expect_failure = True,
    )
