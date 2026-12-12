# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Policy test ensuring factory release jobs never push internal images to GHCR."""

import re
import unittest
from pathlib import Path


def check_release_workflow(text: str) -> list[str]:
    """Return policy violations for a release workflow."""
    violations: list[str] = []
    if re.search(r"REPOSITORY:\s*ghcr\.io/", text):
        violations.append("release workflow sets REPOSITORY to ghcr.io")
    if re.search(r"docker\s+login\s+ghcr\.io\b", text):
        violations.append("release workflow logs in to ghcr.io")
    if "--repository" not in text:
        violations.append("release workflow does not pass --repository to image_push")
    return violations


def check_container_build(path: Path, text: str) -> list[str]:
    """Return policy violations for a factory container BUILD file."""
    violations: list[str] = []
    if re.search(r'repository\s*=\s*"ghcr\.io/', text):
        violations.append(f"{path}: oci_push hardcodes ghcr.io repository")
    return violations


class PushPolicyTest(unittest.TestCase):
    """Verify the repository release workflow and container targets obey the registry policy."""

    def test_rejects_public_registry_push(self) -> None:
        bad_workflow = """
        env:
          REPOSITORY: ghcr.io/tbhb-dev/tbhbdev-api
        run: |
          docker login ghcr.io --username "$ACTOR" --password-stdin
          bazelisk run //factory/api/container:image_push
        """
        violations = check_release_workflow(bad_workflow)
        self.assertEqual(len(violations), 3)

        bad_build = (
            'oci_push(name = "image_push", repository = "ghcr.io/tbhb-dev/tbhbdev-api")'
        )
        self.assertEqual(len(check_container_build(Path("BUILD.bazel"), bad_build)), 1)

    def test_release_workflow_pushes_only_to_internal_registry(self) -> None:
        workflow = Path(".github/workflows/release-components.yml").read_text(
            encoding="utf-8"
        )
        self.assertEqual(check_release_workflow(workflow), [])

    def test_container_targets_do_not_hardcode_public_registry(self) -> None:
        for path in sorted(Path("factory").glob("*/container/BUILD.bazel")):
            text = path.read_text(encoding="utf-8")
            self.assertEqual(check_container_build(path, text), [])


if __name__ == "__main__":
    unittest.main()
