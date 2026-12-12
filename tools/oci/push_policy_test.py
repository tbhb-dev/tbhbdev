# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Policy test ensuring factory release jobs never push internal images to GHCR."""

import re
import unittest
from pathlib import Path


def check_release_workflow(text: str) -> list[str]:
    """Return policy violations for a release workflow."""
    checks = [
        (r"REPOSITORY:\s*ghcr\.io/", "release workflow sets REPOSITORY to ghcr.io"),
        (r"docker\s+login\s+ghcr\.io\b", "release workflow logs in to ghcr.io"),
    ]
    violations = [msg for pattern, msg in checks if re.search(pattern, text)]
    if "--repository" not in text:
        violations.append("release workflow does not pass --repository to image_push")
    return violations


def check_container_build(path: Path, text: str) -> list[str]:
    """Return policy violations for a factory container BUILD file."""
    if re.search(r'repository\s*=\s*"ghcr\.io/', text):
        return [f"{path}: oci_push hardcodes ghcr.io repository"]
    return []


class PushPolicyTest(unittest.TestCase):
    """Verify the repository release workflow and container targets obey the registry policy."""

    def test_rejects_public_registry_push(self) -> None:
        bad = "REPOSITORY: ghcr.io/tbhb-dev/tbhbdev-api\ndocker login ghcr.io\n"
        self.assertEqual(len(check_release_workflow(bad)), 3)

        bad_build = (
            'oci_push(name = "image_push", repository = "ghcr.io/tbhb-dev/tbhbdev-api")'
        )
        self.assertEqual(len(check_container_build(Path("BUILD.bazel"), bad_build)), 1)

    def test_release_workflow_pushes_only_to_internal_registry(self) -> None:
        self.assertEqual(
            check_release_workflow(
                Path(".github/workflows/release-components.yml").read_text("utf-8")
            ),
            [],
        )

    def test_container_targets_do_not_hardcode_public_registry(self) -> None:
        for path in sorted(Path("factory").glob("*/container/BUILD.bazel")):
            self.assertEqual(check_container_build(path, path.read_text("utf-8")), [])


if __name__ == "__main__":
    unittest.main()
