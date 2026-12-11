# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

load("@rules_go//go:def.bzl", "go_binary", "go_library")
load("@tbhb_rules//repo:defs.bzl", "repo_files")

repo_files(visibility = ["//factory/agent-capacity:__pkg__"])

go_library(
    name = "agent-capacity_lib",
    srcs = ["entry.go"],
    importpath = "github.com/tbhb-dev/tbhbdev/factory/agent-capacity/cmd/agent-capacity",
    visibility = ["//visibility:private"],
    deps = ["//factory/agent-capacity/internal/cli"],
)

go_binary(
    name = "agent-capacity",
    embed = [":agent-capacity_lib"],
    pure = "on",
    visibility = ["//factory:__subpackages__"],
)
