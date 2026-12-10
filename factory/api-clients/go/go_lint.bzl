# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Uses the repository's Go lint settings for the client module."""

load("@tbhb_rules_go//:defs.bzl", "golangci_lint_aspect_factory", "golangci_lint_test_factory")

golangci_lint = golangci_lint_aspect_factory(
    config = Label("//factory/api-clients/go:.golangci.yml"),
    go_mod = Label("//factory/api-clients/go:go.mod"),
)

golangci_lint_test = golangci_lint_test_factory(golangci_lint)
