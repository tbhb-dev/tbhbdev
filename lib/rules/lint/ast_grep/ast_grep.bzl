# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Test an ast-grep project's rules."""

load("@rules_shell//shell:sh_test.bzl", "sh_test")

visibility("//lint/...")

def ast_grep_test(name, rule_dir):
    """Run the valid and invalid cases declared by an ast-grep project.

    Args:
        name: Test target name.
        rule_dir: Filegroup containing sgconfig.yml, rules, and testConfigs files.
    """
    tool = Label("@tbhb_rules_ast_grep//:ast-grep")
    sh_test(
        name = name,
        srcs = [Label(":ast_grep_test.sh")],
        args = ["rules", "$(rlocationpaths {})".format(rule_dir)],
        data = [rule_dir, tool],
        env = {"AST_GREP_RLOCATIONPATH": "$(rlocationpath {})".format(tool)},
    )
