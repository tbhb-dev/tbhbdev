# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Vet the service-management fixture corpus with the pinned CUE tool."""

import json
import subprocess
import sys
from pathlib import Path
from typing import cast

from tbhbdev.content.model import normalize
from tbhbdev.pull_request.frontmatter import parse_frontmatter

SCHEMAS = Path("factory/cli/schemas")
TESTDATA = Path("factory/cli/src/tbhbdev/sm/schemas/testdata")


def main() -> int:
    """Report mismatches between CUE's verdict and each fixture's suffix."""
    cue = Path(sys.argv[1]).resolve()
    failures = []
    for kind, variant, definition in (
        ("issue", "request", "#TypedIssue & #Variant"),
        ("issue-comment", "transition", "#Variant"),
    ):
        schema_files = ["core.cue", "taxonomy.cue", f"{kind}.{variant}.cue"]
        for outcome, expected in (("valid", 0), ("invalid", 1)):
            paths = sorted((TESTDATA / variant).glob(f"*.{outcome}.*"))
            if not paths:
                failures.append(f"Missing {outcome} {variant} fixtures")
            for path in paths:
                metadata, body = parse_frontmatter(path.read_text(encoding="utf-8"))
                draft = normalize(
                    body.lstrip("\n"),
                    object=kind,
                    variant=variant,
                    metadata=cast("dict[str, object]", metadata or {}),
                )
                result = subprocess.run(
                    [
                        str(cue),
                        "vet",
                        "-c",
                        "-d",
                        definition,
                        *(str(SCHEMAS / name) for name in schema_files),
                        "json:",
                        "-",
                    ],
                    input=json.dumps(draft),
                    capture_output=True,
                    encoding="utf-8",
                    check=False,
                )
                if result.returncode != expected:
                    failures.append(f"{path}: unexpected CUE verdict\n{result.stderr}")
    if failures:
        print("\n".join(failures), file=sys.stderr)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
