# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Exercise the prose length rule on files with known byte counts."""

load("//lint:defs.bzl", "prose_length_test")
load("//testing:defs.bzl", "expect_failure_test")

def prose_length_test_suite(name):
    """Declares tests that check the gate's exit status and diagnostics.

    Args:
        name: Name of the suite and prefix of its targets.
    """
    directory = name + "_fixtures"
    boundary = directory + "/boundary.md"
    markdown = directory + "/note.md"
    other = directory + "/other/note.md"
    text = directory + "/note.txt"
    path = native.package_name() + "/" + markdown
    other_path = native.package_name() + "/" + other

    fixtures = {
        boundary: "word",
        markdown: "caf\\303\\251",
        other: "caf\\303\\251!",
        text: "caf\\303\\251",
    }
    for index, (file, content) in enumerate(fixtures.items()):
        native.genrule(
            name = "{}_fixture_{}".format(name, index),
            testonly = True,
            outs = [file],
            cmd = "printf '{}' > \"$@\"".format(content),
        )

    tests = []
    for case, srcs, exclude, ratchet in [
        ("boundary", [boundary], [], {native.package_name() + "/" + boundary: 3}),
        ("excluded", [markdown], [path], {}),
        ("text", [text], [], {}),
        ("ratchet_unchanged", [markdown], [], {path: 5}),
    ]:
        target = name + "_" + case
        prose_length_test(
            name = target,
            srcs = srcs,
            max_tokens = 1,
            exclude = exclude,
            ratchet = ratchet,
        )
        tests.append(target)

    for case, srcs, exclude, ratchet, pattern in [
        ("strict", [markdown], [], {}, path + ": 1[.]25 estimated tokens"),
        (
            "exact",
            [markdown, other],
            [path, native.package_name() + "/**/note.md"],
            {},
            other_path + ": 1[.]50 estimated tokens",
        ),
        ("ratchet_growth", [other], [], {other_path: 5}, other_path + ": 1[.]50 estimated tokens"),
        ("ratchet_new_file", [markdown, other], [], {path: 5}, other_path + ": 1[.]50 estimated tokens"),
    ]:
        target = name + "_" + case
        prose_length_test(
            name = target + "_subject",
            srcs = srcs,
            max_tokens = 1,
            exclude = exclude,
            ratchet = ratchet,
            tags = ["manual"],
        )
        expect_failure_test(
            name = target,
            test = ":" + target + "_subject",
            pattern = pattern,
            exit_status = 1,
        )
        tests.append(target)

    native.test_suite(name = name, tests = tests)
