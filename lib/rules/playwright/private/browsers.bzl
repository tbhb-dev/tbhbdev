# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""The pinned Chromium headless shell behind @tbhb_rules_playwright//:chromium.

Every archive is a literal `http_archive` call, one per platform, as in
tbhb_rules' pins. Playwright finds a browser by its revision, so each archive
unpacks under `chromium_headless_shell-<revision>/`, beside the platform's
own top directory (`chrome-headless-shell-<platform>/`), which is the layout
`playwright install` writes under PLAYWRIGHT_BROWSERS_PATH.

The URLs carry the browser version and the directories the revision, both
from browsers.json in playwright-core at PLAYWRIGHT_VERSION. A Playwright
bump moves all four archives and both constants together: read the new
browsers.json, update the URLs, the sha256s and the constants, and the e2e
smoke module's revision check proves they match its playwright-core.
"""

load("@bazel_tools//tools/build_defs/repo:http.bzl", "http_archive")

# The playwright-core release these browsers belong to, and its
# browsers.json entries for chromium-headless-shell.
PLAYWRIGHT_VERSION = "1.66.0"
CHROMIUM_HEADLESS_SHELL_REVISION = "1259"
CHROMIUM_HEADLESS_SHELL_VERSION = "160.0.8195.19"

_PREFIX = "chromium_headless_shell-" + CHROMIUM_HEADLESS_SHELL_REVISION

_BUILD = """filegroup(
    name = "browsers",
    srcs = glob(["**"], exclude = ["BUILD.bazel", "WORKSPACE"]),
    visibility = ["//visibility:public"],
)
"""

def _browsers_impl(mctx):
    http_archive(
        name = "tbhb_rules_playwright_chromium_headless_shell_linux_arm64",
        add_prefix = _PREFIX,
        build_file_content = _BUILD,
        sha256 = "ed459b696ed0f854e19facbd7f231b2282f1d707fe0c48d153e8ba4e872c846b",
        url = "https://cdn.playwright.dev/builds/cft/160.0.8195.19/linux-arm64/chrome-headless-shell-linux-arm64.zip",
    )

    http_archive(
        name = "tbhb_rules_playwright_chromium_headless_shell_linux_x86_64",
        add_prefix = _PREFIX,
        build_file_content = _BUILD,
        sha256 = "0809928b7d89fff5fbb0f135afd93b950be8d4260631eda83f9ab7bda23e5e2b",
        url = "https://cdn.playwright.dev/builds/cft/160.0.8195.19/linux64/chrome-headless-shell-linux64.zip",
    )

    http_archive(
        name = "tbhb_rules_playwright_chromium_headless_shell_macos_arm64",
        add_prefix = _PREFIX,
        build_file_content = _BUILD,
        sha256 = "b3d3f679305164de15141ae6d47ee77684aeaf27df18385e0e511601e38ca3da",
        url = "https://cdn.playwright.dev/builds/cft/160.0.8195.19/mac-arm64/chrome-headless-shell-mac-arm64.zip",
    )

    http_archive(
        name = "tbhb_rules_playwright_chromium_headless_shell_windows_x86_64",
        add_prefix = _PREFIX,
        build_file_content = _BUILD,
        sha256 = "4dec27f774b4f0dd935c81fcddd480ec8bba5f80acc3d57331164966d7dd9e25",
        url = "https://cdn.playwright.dev/builds/cft/160.0.8195.19/win64/chrome-headless-shell-win64.zip",
    )

    return mctx.extension_metadata(reproducible = True)

browsers = module_extension(
    implementation = _browsers_impl,
    doc = "The pinned Chromium headless shell archives, one per platform.",
)
