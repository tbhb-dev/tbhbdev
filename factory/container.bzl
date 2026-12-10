# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""One distroless image per factory binary, pushed by digest."""

load("@bazel_skylib//rules:native_binary.bzl", "native_test")
load("@bazel_skylib//rules:write_file.bzl", "write_file")
load("@rules_oci//oci:defs.bzl", "oci_image", "oci_image_index", "oci_load", "oci_push")
load("@rules_pkg//pkg:tar.bzl", "pkg_tar")
load("@tbhb_rules_python//:defs.bzl", "python_tool")

def factory_image(name, binary, repository, cmd = None, exposed_ports = None):
    """Builds the image for a static Go binary and the targets that ship it.

    The image runs as user 65532 on the distroless static base, with the binary
    as its entrypoint. Defines `<name>_binary`, `<name>`, `<name>_multiarch`,
    `<name>_push`, `<name>_load` and `<name>_config_test`.

    Args:
        name: Name of the image target.
        binary: Label of the static Go binary, named `<entrypoint>` in the image.
        repository: Registry repository the push target writes to.
        cmd: Default arguments for the entrypoint.
        exposed_ports: Ports the image declares.
    """
    entrypoint = "/" + Label(binary).name
    pkg_tar(
        name = name + "_binary",
        srcs = [binary],
        mode = "0555",
        package_dir = "/",
    )
    oci_image(
        name = name,
        base = "@distroless_static",
        cmd = cmd,
        entrypoint = [entrypoint],
        exposed_ports = exposed_ports,
        tars = [":" + name + "_binary"],
        user = "65532:65532",
    )
    oci_image_index(
        name = name + "_multiarch",
        images = [":" + name],
        platforms = [
            "@rules_go//go/toolchain:linux_amd64",
            "@rules_go//go/toolchain:linux_arm64",
        ],
    )

    # Pushes the index by digest, with no tag. The release workflow runs it.
    oci_push(
        name = name + "_push",
        image = ":" + name + "_multiarch",
        repository = repository,
    )
    oci_load(
        name = name + "_load",
        image = ":" + name,
        repo_tags = [Label(binary).name + ":local"],
        tags = ["manual"],
    )
    write_file(
        name = name + "_config_source",
        out = name + "_config_test.py",
        content = [
            "# SPDX-License-Identifier: Apache-2.0",
            "# Copyright Tony Burns",
            "",
            "\"\"\"Check the OCI entrypoint and user of the built image.\"\"\"",
            "",
            "import json",
            "from pathlib import Path",
            "import sys",
            "import unittest",
            "",
            "",
            "layout = Path(sys.argv[1])",
            "",
            "",
            "def blob(digest):",
            "    algorithm, value = digest.split(\":\", 1)",
            "    return layout / \"blobs\" / algorithm / value",
            "",
            "",
            "index = json.loads((layout / \"index.json\").read_text())",
            "manifest = json.loads(blob(index[\"manifests\"][0][\"digest\"]).read_text())",
            "config = json.loads(blob(manifest[\"config\"][\"digest\"]).read_text())[\"config\"]",
            "check = unittest.TestCase()",
            "check.assertEqual(config[\"Entrypoint\"], [\"%s\"])" % entrypoint,
            "check.assertEqual(config[\"User\"], \"65532:65532\")",
        ],
    )
    python_tool(
        name = name + "_config_check",
        main = name + "_config_test.py",
    )

    # The multi-arch index is data so a test run also builds both Linux images.
    native_test(
        name = name + "_config_test",
        src = ":" + name + "_config_check",
        args = ["$(rootpath :" + name + ")"],
        data = [
            ":" + name,
            ":" + name + "_multiarch",
        ],
    )
