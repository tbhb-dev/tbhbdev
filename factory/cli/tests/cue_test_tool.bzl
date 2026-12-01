"""The review tests use the cue release that mise.toml pins, as locked in mise.lock."""

_PLATFORMS = {
    ("linux", "amd64"): "linux-x64",
    ("linux", "x86_64"): "linux-x64",
    ("linux", "aarch64"): "linux-arm64",
    ("linux", "arm64"): "linux-arm64",
    ("mac os x", "aarch64"): "macos-arm64",
    ("mac os x", "arm64"): "macos-arm64",
}

def _cue_test_tool_impl(repository_ctx):
    platform = _PLATFORMS.get((repository_ctx.os.name, repository_ctx.os.arch))
    if platform == None:
        fail("No pinned CUE test tool for {} {}".format(repository_ctx.os.name, repository_ctx.os.arch))
    header = '[tools.cue."platforms.{}"]'.format(platform)
    lock = repository_ctx.read(repository_ctx.attr._lock)
    if header not in lock:
        fail("mise.lock has no cue entry for " + platform)
    section = lock.split(header)[1].split("\n[")[0]
    fields = {}
    for line in section.splitlines():
        if " = " in line:
            key, value = line.split(" = ", 1)
            fields[key] = value.strip('"')
    version = [line for line in repository_ctx.read(repository_ctx.attr._config).splitlines() if line.startswith("cue = ")]
    if len(version) != 1 or "/v{}/".format(version[0].split('"')[1]) not in fields["url"]:
        fail("mise.lock does not lock the cue version in mise.toml")
    repository_ctx.download_and_extract(
        url = fields["url"],
        sha256 = fields["checksum"].removeprefix("sha256:"),
    )
    repository_ctx.file("BUILD.bazel", 'exports_files(["cue"])\n')

cue_test_tool = repository_rule(
    implementation = _cue_test_tool_impl,
    attrs = {
        "_config": attr.label(default = Label("//:mise.toml")),
        "_lock": attr.label(default = Label("//:mise.lock")),
    },
)
