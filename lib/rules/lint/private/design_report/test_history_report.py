# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import json
import subprocess
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main

from history_report import main as run_report


class HistoryReportTest(TestCase):
    def test_history_ranks_coupling_and_hotspots(self) -> None:
        with TemporaryDirectory() as tmp:
            repo = Path(tmp)
            cli = repo / "factory/cli"
            sources = {
                "src/a.py": "def run():\n    if ready():\n        return 1\n",
                "cmd/b.go": "package main\n",
                "src/c.py": "def run():\n    pass\n",
                "src/removed.py": "pass\n",
            }
            for name in sources:
                (cli / name).parent.mkdir(parents=True, exist_ok=True)
            git = [
                "git",
                "-C",
                tmp,
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test",
            ]
            subprocess.run([*git, "init", "--quiet"], check=True)
            changes = [
                tuple(sources),
                ("src/a.py", "cmd/b.go"),
                ("src/a.py", "cmd/b.go", "src/c.py"),
                ("src/c.py", "src/removed.py"),
                ("src/c.py",),
            ]
            for revision, files in enumerate(changes):
                for name in files:
                    path = cli / name
                    comment = "#" if path.suffix == ".py" else "//"
                    text = f"{sources[name]}{comment} {revision}\n"
                    path.write_text(text, encoding="utf-8")
                if revision == 3:
                    (cli / "src/removed.py").unlink()
                subprocess.run([*git, "add", "."], check=True)
                subprocess.run(
                    [*git, "commit", "--no-gpg-sign", "-qm", str(revision)],
                    check=True,
                )
            go = repo / "go.json"
            go.write_text(json.dumps({"files": {"cmd/b.go": 3}}), encoding="utf-8")
            history = repo / "history.z"
            with history.open("wb") as file:
                subprocess.run(
                    [
                        "git",
                        "-C",
                        str(cli),
                        "log",
                        "--no-merges",
                        "--no-renames",
                        "--name-only",
                        "-z",
                        "--format=tformat:%x00",
                        "--relative",
                        "--",
                        ".",
                    ],
                    stdout=file,
                    check=True,
                )
            output = StringIO()
            with redirect_stdout(output):
                run_report([str(cli), str(go), str(history)])
        report = output.getvalue()
        coupling, hotspots = report.split("## Hotspots")
        assert [line for line in coupling.splitlines() if line.startswith("- ")] == [
            "- <code>cmd/b.go</code> and <code>src/a.py</code> · 3 commits",
            "- <code>cmd/b.go</code> and <code>src/c.py</code> · 2 commits",
            "- <code>src/a.py</code> and <code>src/c.py</code> · 2 commits",
        ]
        assert [line for line in hotspots.splitlines() if line.startswith("- ")] == [
            "- <code>cmd/b.go</code> · 9 (3 commits x 3 complexity)",
            "- <code>src/a.py</code> · 6 (3 commits x 2 complexity)",
            "- <code>src/c.py</code> · 4 (4 commits x 1 complexity)",
        ]


if __name__ == "__main__":
    main()
