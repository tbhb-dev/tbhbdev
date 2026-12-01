# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""`gitleaks_history`: scans the workspace's git history for secrets."""

load("@bazel_skylib//lib:shell.bzl", "shell")
load("//shell:defs.bzl", "SHELL_ATTRS", "SHELL_TOOLCHAINS", "path_dir", "shell_executable")

# Internal: consumers load //lint:defs.bzl.
visibility("//lint/...")

_PRIVATE = Label("//lint/private:gitleaks_private_required")

def _gitleaks_history_impl(ctx, test_mode = False):
    git = ctx.executable.git
    script = ctx.actions.declare_file(ctx.label.name + ".sh")
    ctx.actions.expand_template(
        template = ctx.file._runner,
        output = script,
        substitutions = {
            "@@CONFIG@@": shell.quote(ctx.file.config.short_path.removeprefix("../" + ctx.label.repo_name + "/") if ctx.file.config else ""),
            "@@GIT_DIR@@": path_dir(ctx.attr.git),
            "@@TEST_MODE@@": "1" if test_mode else "''",
            "@@TOOL@@": ctx.executable.tool.short_path,
        },
        is_executable = True,
    )
    runfiles = ctx.runfiles(files = [ctx.executable.tool, git] + ([ctx.file.config] if test_mode else []))
    runfiles = runfiles.merge(ctx.attr.tool[DefaultInfo].default_runfiles)
    runfiles = runfiles.merge(ctx.attr.git[DefaultInfo].default_runfiles)
    executable, runfiles = shell_executable(ctx, script, runfiles)
    return [DefaultInfo(executable = executable, runfiles = runfiles)]

def _gitleaks_history_test_impl(ctx):
    if not ctx.file.config:
        fail("gitleaks_history_test needs a config: the test finds the checkout through it")
    return _gitleaks_history_impl(ctx, test_mode = True) + [
        RunEnvironmentInfo(inherited_environment = ["GITLEAKS_HISTORY_RANGE"] + ctx.attr.env_inherit),
        testing.ExecutionInfo(ctx.attr.execution_requirements),
    ]

_ATTRS = SHELL_ATTRS | {
    "config": attr.label(
        allow_single_file = True,
        doc = "gitleaks config, a file of the main repository.",
    ),
    "git": attr.label(
        default = "@tbhb_rules_git//:git",
        executable = True,
        cfg = "target",
        allow_files = True,
        doc = "The git put first on PATH for gitleaks.",
    ),
    "tool": attr.label(
        default = Label("//lint/private:gitleaks"),
        executable = True,
        cfg = "target",
        allow_files = True,
        doc = "The gitleaks executable. The default requires the private config under `--//lint:gitleaks_private_config`; see `gitleaks_tool`.",
    ),
    "_runner": attr.label(
        default = ":gitleaks_history.sh.tpl",
        allow_single_file = True,
    ),
}

gitleaks_history = rule(
    implementation = _gitleaks_history_impl,
    executable = True,
    toolchains = SHELL_TOOLCHAINS,
    doc = """Scans the workspace's git history with gitleaks; run it with `bazel run`.

Fails on any finding, when the repository has no commits, and when gitleaks
scans no commits although the history holds added content (gitleaks exits 0 when
its own git invocation fails), and, under
`--//lint:gitleaks_private_config`, without the private config in
`GITLEAKS_CONFIG_TOML`. A shallow clone scans only the commits it
has, so CI should fetch the full history. It scans every ref unless given
`--log-opts`: `bazel run <target> -- --log-opts=HEAD` scans only the
checked-out branch. The private config
(`GITLEAKS_CONFIG_TOML`) changes out of band; its changes surface on the next
full scan (push to main), the same accepted limit as a rules version bump.
The working tree is `gitleaks_test`'s job.""",
    attrs = _ATTRS,
)

_gitleaks_history_test = rule(
    implementation = _gitleaks_history_test_impl,
    test = True,
    toolchains = SHELL_TOOLCHAINS,
    doc = """Scans the commits of `GITLEAKS_HISTORY_RANGE` (`BASE..HEAD`, full commit IDs) with gitleaks.

Pass the range with `bazel test --test_env=GITLEAKS_HISTORY_RANGE=<base>..<head>`.
The range is the test's only input that changes between runs, so a rerun on the
same range reuses the cached result, and a new range reruns the scan. Fails on
any finding, without a range in that form, when the base is missing from a
shallow clone, when gitleaks scans no commits although the range holds added
content, and, under `--//lint:gitleaks_private_config`, without the private
config in `GITLEAKS_CONFIG_TOML`. The test reads the checkout outside the
sandbox, so it needs the `local` and `no-sandbox` tags (the macro sets them).""",
    attrs = _ATTRS | {
        "env_inherit": attr.string_list(
            doc = "More environment variables taken from the environment Bazel runs in.",
        ),
        "execution_requirements": attr.string_dict(
            doc = "Execution requirements for the test action.",
        ),
    },
)

def gitleaks_history_test(name, config, tags = [], **kwargs):
    """Scans the commit range in `GITLEAKS_HISTORY_RANGE` for secrets; see the rule.

    Args:
        name: Target name.
        config: A gitleaks config of the main repository, such as `.gitleaks.toml`.
        tags: Tags; `local` and `no-sandbox` are added.
        **kwargs: Passed to the test rule.
    """
    _gitleaks_history_test(
        name = name,
        config = config,
        env_inherit = select({
            _PRIVATE: ["GITLEAKS_CONFIG_TOML"],
            "//conditions:default": [],
        }),
        execution_requirements = select({
            _PRIVATE: {"no-remote-cache": "1"},
            "//conditions:default": {},
        }),
        tags = tags + [t for t in ["local", "no-sandbox"] if t not in tags],
        **kwargs
    )
