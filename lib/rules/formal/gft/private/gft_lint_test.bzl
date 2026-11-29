# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Check goal-function tree data against its schemas, lint it and compare its counts."""

load("@rules_shell//shell:sh_test.bzl", "sh_test")

visibility(["//"])

COUNTS = ["nodes", "phases", "triggers", "fault_tree_leaves", "state_variables", "errors", "implicit_dont_act"]

def gft_lint_test(name, tree, state_variables, fault_tree, expect, **kwargs):
    """Checks goal-function tree data and compares what the lint counts with `expect`.

    Args:
        name: Test name.
        tree: Tree fragment files.
        state_variables: State variable registry file.
        fault_tree: Fault tree file.
        expect: Dict of the counts the lint must report, with the keys of COUNTS.
        **kwargs: Test attributes.
    """
    if sorted(expect.keys()) != sorted(COUNTS):
        fail("expect needs exactly the keys " + ", ".join(COUNTS))
    tools = [Label("@tbhb_rules_cue//:cue"), Label("//private:gft.cue"), Label("//private:lint")]
    where = lambda label: "$(rlocationpath {})".format(label)
    sh_test(
        name = name,
        srcs = [Label("//private:gft_lint_test.sh")],
        args = [where(tool) for tool in tools] + ["--tree=" + where(t) for t in tree] + [
            "--state-variables=" + where(state_variables),
            "--fault-tree=" + where(fault_tree),
        ] + ["--expect={}={}".format(key, expect[key]) for key in COUNTS],
        data = tools + tree + [state_variables, fault_tree],
        **kwargs
    )
