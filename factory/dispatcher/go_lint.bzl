# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Go lint tests using the dispatcher configuration."""

load("@tbhb_rules_go//:defs.bzl", "golangci_lint_aspect_factory", "golangci_lint_test_factory")

golangci_lint = golangci_lint_aspect_factory(
    config = Label("//factory/dispatcher:.golangci.yml"),
    go_mod = Label("//factory/dispatcher:go.mod"),
)

golangci_lint_test = golangci_lint_test_factory(golangci_lint)
