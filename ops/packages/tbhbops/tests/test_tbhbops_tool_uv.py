"""Check that the tool role's uv steps run outside the archive's mise config."""

import os
import stat
import subprocess
from pathlib import Path

import jinja2
import pytest
import yaml

ROLE = next(
    path / "ansible" / "roles" / "tbhbops_tool"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles" / "tbhbops_tool").is_dir()
)
SHIM = """#!/bin/sh
if [ -e "$PWD/mise.toml" ]; then
  echo "mise ERROR Config files in $PWD/mise.toml are not trusted" >&2
  exit 1
fi
printf '%s\\n' "$*" > "$FAKE_UV_LOG"
"""


def _uv_command(tasks_file: str, subcommand: str) -> dict:
    tasks = yaml.safe_load((ROLE / "tasks" / tasks_file).read_text(encoding="utf-8"))
    [task] = [
        step["ansible.builtin.command"]
        for step in tasks[0]["block"]
        if "ansible.builtin.command" in step
        and step["ansible.builtin.command"]["argv"][:2] == ["uv", subcommand]
    ]
    return task


@pytest.mark.parametrize(
    ("tasks_file", "subcommand"),
    [("source.yml", "export"), ("build.yml", "build")],
)
def test_tbhbops_tool_resolves_real_uv(
    tmp_path: Path, tasks_file: str, subcommand: str
) -> None:
    archive = tmp_path / "archive"
    archive.mkdir()
    (archive / "mise.toml").write_text("[tools]\n", encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    shim = bin_dir / "uv"
    shim.write_text(SHIM, encoding="utf-8")
    shim.chmod(shim.stat().st_mode | stat.S_IXUSR)
    log = tmp_path / "uv.log"
    command = _uv_command(tasks_file, subcommand)
    env = jinja2.Environment(undefined=jinja2.StrictUndefined)
    variables = {"tbhbops_tool_source": {"path": str(archive)}}
    argv = [env.from_string(arg).render(variables) for arg in command["argv"]]
    chdir = env.from_string(command["chdir"]).render(variables)

    result = subprocess.run(
        argv,
        cwd=chdir,
        env={
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "FAKE_UV_LOG": str(log),
        },
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "--directory" in argv
    assert argv[argv.index("--directory") + 1] == str(archive)
