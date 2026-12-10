# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Write golden fixtures from the Python content writers for the Go ports.

The writers are read from `PINNED_COMMIT`, not from the working tree, so a
later change or removal of the Python source cannot move a fixture.
"""

import json
import os
import subprocess  # nosec B404
import sys
from pathlib import Path
lazy from collections.abc import Callable
lazy from types import ModuleType

PINNED_COMMIT = "4de3a9c81b577ab6a92871fe693f0aa263c940b4"
WRITER_PATH = "factory/cli/src/tbhbdev/content_model.py"
_FENCE = '```json tbhbdev-record\n{"version": 1, "values": {"a": 1}}\n```\n'
_ISSUE = "# Title\n\nBody text.\n\n## Steps\n\n- [x] one\n- [ ] two\n"
# Function name -> case name -> keyword arguments for the writer.
CASES: dict[str, dict[str, dict[str, object]]] = {
    "split_issue_record": {
        "no-record": {"markdown": _ISSUE},
        "trailing-record": {"markdown": f"{_ISSUE}\n{_FENCE}"},
        "unclosed-fence": {
            "markdown": '```json tbhbdev-record\n{"version": 1, "values": {}}\n'
        },
        "wrong-version": {
            "markdown": '```json tbhbdev-record\n{"version": 2, "values": {}}\n```\n'
        },
    },
    "render_issue_body": {
        "empty-body": {"body": "", "record": {"a": 1}},
        "replaces-record": {"body": f"{_ISSUE}\n{_FENCE}", "record": {"b": "é"}},
    },
    "normalize": {
        "issue": {
            "markdown": f"# Title\n\nBody text.\n\n{_FENCE}",
            "object": "issue",
            "variant": "default",
            "metadata": {"n": 1},
        },
        "untitled": {
            "markdown": "no title\n",
            "object": "issue",
            "variant": "default",
            "metadata": {},
        },
    },
}


def pinned_source(commit: str, repo: Path) -> str:
    """Return the writer module's source at `commit` in the git repo `repo`."""
    return subprocess.run(  # noqa: S603  # nosec B603 B607 -- Fixed git arguments.
        ["git", "show", f"{commit}:{WRITER_PATH}"],  # noqa: S607 -- PATH lookup.
        check=True,
        cwd=repo,
        capture_output=True,
        text=True,
    ).stdout


def load_writers(source: str) -> ModuleType:
    """Import the writer module from its source text."""
    module = ModuleType("pinned_content_model")
    exec(compile(source, WRITER_PATH, "exec"), module.__dict__)  # noqa: S102  # nosec B102 -- Pinned repository source.
    return module


def _dump(value: object) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


def _result(writer: Callable[..., object], arguments: dict[str, object]) -> object:
    try:
        return {"result": writer(**arguments)}
    except (ValueError, TypeError) as error:
        return {"error": type(error).__name__, "message": str(error)}


def generate(writers: ModuleType, output: Path) -> None:
    """Rewrite every fixture pair under `output` from the writers."""
    for function, cases in CASES.items():
        folder = output / function
        folder.mkdir(parents=True, exist_ok=True)
        for stale in folder.glob("*.json"):
            stale.unlink()
        for name, arguments in cases.items():
            result = _result(getattr(writers, function), arguments)
            (folder / f"{name}.input.json").write_text(_dump(arguments), "utf-8")
            (folder / f"{name}.output.json").write_text(_dump(result), "utf-8")


def main(argv: list[str]) -> int:
    """Write the fixtures to the folder in `argv`, or the checkout's folder."""
    repo = Path(os.environ.get("BUILD_WORKSPACE_DIRECTORY", "."))
    generate(
        load_writers(pinned_source(PINNED_COMMIT, repo)),
        Path(argv[0])
        if argv
        else repo / "factory/content/testdata/record-compatibility",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
