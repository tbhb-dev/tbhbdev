# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""golangci-lint aspects and tests for the sibling-module fixture."""

load("//:defs.bzl", "golangci_lint_aspect_factory", "golangci_lint_test_factory")

app_lint = golangci_lint_aspect_factory(
    config = Label("//tests/siblings/app:.golangci.yml"),
    go_mod = Label("//tests/siblings/app:go.mod"),
)

app_lint_test = golangci_lint_test_factory(app_lint)

lib_lint = golangci_lint_aspect_factory(
    config = Label("//tests/siblings/lib:.golangci.yml"),
    go_mod = Label("//tests/siblings/lib:go.mod"),
)

lib_lint_test = golangci_lint_test_factory(lib_lint)
