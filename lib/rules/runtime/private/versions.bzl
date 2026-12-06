# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""The pinned uv, which installs the interpreter and the locked packages.

uv's own download metadata pins the python-build-standalone build for each
Python version, with its sha256, so the interpreter moves with this pin.

Each asset line carries the release URL, which holds the version, and the
asset's sha256, the shape a Renovate regex manager with the
github-release-attachments datasource reads and rewrites.

uv is the one pinned tool that doesn't go through a //pins hub: the runtime
repository rule runs it while fetching, and a hub's targets exist only at
build time.
"""

# Internal: load //runtime:defs.bzl.
visibility("//runtime/...")

# Release assets of astral-sh/uv: asset name -> (url, sha256), one literal
# per line for Renovate's regex manager.
UV_ASSETS = {
    "uv-aarch64-apple-darwin": ("https://github.com/astral-sh/uv/releases/download/0.13.11/uv-aarch64-apple-darwin.tar.gz", "616883f2325f29ae6788147da00ad262cadd54eae17c8c79c61f848697deefbd"),
    "uv-aarch64-unknown-linux-gnu": ("https://github.com/astral-sh/uv/releases/download/0.13.11/uv-aarch64-unknown-linux-gnu.tar.gz", "93abb5e26e6230ed38085027eb0bea73304c157d0313607a662bc92dbdd1b64c"),
    "uv-x86_64-pc-windows-msvc": ("https://github.com/astral-sh/uv/releases/download/0.13.11/uv-x86_64-pc-windows-msvc.zip", "a3d41202a941be98284f1bd00dd469e9a2450e2207885b1db85b8680ba843b8b"),
    "uv-x86_64-unknown-linux-gnu": ("https://github.com/astral-sh/uv/releases/download/0.13.11/uv-x86_64-unknown-linux-gnu.tar.gz", "302504ac093f11a479d0618c2ebacd08ebeae16eb396b95a306a303a1a5ae6e3"),
}

# (os, arch) as repository_ctx reports them -> asset name. Windows reports
# its release in the name ("windows 11"), so _uv matches it as "windows".
UV_PLATFORMS = {
    ("linux", "aarch64"): "uv-aarch64-unknown-linux-gnu",
    ("linux", "amd64"): "uv-x86_64-unknown-linux-gnu",
    ("linux", "x86_64"): "uv-x86_64-unknown-linux-gnu",
    ("mac os x", "aarch64"): "uv-aarch64-apple-darwin",
    ("windows", "amd64"): "uv-x86_64-pc-windows-msvc",
}
