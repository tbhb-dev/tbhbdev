# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import re
import shlex
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).absolute().parents[2]
BASELINE = ROOT / "repo/baseline"
SOURCE = "files/.github/gitleaks-hook.sh"
MISE_SOURCE = "files/mise.toml.baseline"
CONFIGS = sorted((BASELINE / "seed").glob("*/pre-commit-config.yaml"))
GITLEAKS_STUB = r"""#!/bin/sh
printf '%s\n' "$0" "$@"
for config do :; done
cat -- "$config" > "$CAPTURE_CONFIG" || exit 2
if [ "$1" = stdin ]; then
  IFS= read -r message
  printf '%s\n' "$message"
fi
"""
WRONG_PATH_GITLEAKS = r"""#!/bin/sh
if [ "$1" = version ]; then
  printf '8.29.0\n'
  exit 0
fi
printf 'wrong PATH gitleaks should not run\n' >&2
exit 99
"""
MISE_STUB = r"""#!/bin/sh
if [ "$1" != exec ] || [ "$2" != "gitleaks@$EXPECTED_PIN" ] \
  || [ "$3" != -- ] || [ "$4" != gitleaks ]; then
  printf 'unexpected mise args: %s\n' "$*" >&2
  exit 98
fi
shift 4
exec "$PINNED_GITLEAKS" "$@"
"""


@pytest.fixture
def pinned_version() -> str:
    pins = (ROOT / "pins/extensions.bzl").read_text()
    versions: set[str] = set(
        re.findall(r"/gitleaks/releases/download/v([^/]+)/gitleaks_", pins)
    )
    assert len(versions) == 1, versions
    return versions.pop()


def test_hook_pin(pinned_version: str) -> None:
    script = (BASELINE / SOURCE).read_text()
    assert "expected_version=" not in script
    mise = tomllib.loads((BASELINE / MISE_SOURCE).read_text())
    assert mise["tools"].get("gitleaks") == pinned_version


def _prepare_checkout(tmp_path: Path, *, pin_in_mise: bool) -> Path:
    source = BASELINE / SOURCE
    manifest = tomllib.loads((BASELINE / "manifest.toml").read_text())
    (entry,) = (entry for entry in manifest["file"] if entry["source"] == SOURCE)
    assert entry["mode"] == "bytes"
    assert entry["visibility"] == "all"
    assert "kinds" not in entry
    script = Path(entry["path"])
    shim = Path(".bazel_env/bin/gitleaks")
    policy = BASELINE / "files/.gitleaks.toml"
    (tmp_path / script).parent.mkdir(parents=True)
    shutil.copyfile(source, tmp_path / script)
    shutil.copyfile(policy, tmp_path / policy.name)
    if pin_in_mise:
        shutil.copyfile(BASELINE / MISE_SOURCE, tmp_path / "mise.toml")
    else:
        (tmp_path / "mise.toml").write_text('[tools]\nprek = "0.5.10"\n')

    path = tmp_path / "bin"
    path.mkdir()
    for command in ("bash", "cat"):
        located = shutil.which(command)
        assert located is not None, command
        (path / command).symlink_to(located)
    wrong_gitleaks = path / "gitleaks"
    wrong_gitleaks.write_text(WRONG_PATH_GITLEAKS)
    wrong_gitleaks.chmod(0o755)
    return shim


@pytest.mark.parametrize("config", CONFIGS, ids=[p.parent.name for p in CONFIGS])
@pytest.mark.parametrize(
    "case",
    [
        pytest.param((0o755, True, True, None), id="shim-first"),
        pytest.param((None, True, True, None), id="mise-fallback"),
        pytest.param((0o644, True, True, None), id="shim-not-executable"),
        pytest.param(
            (
                None,
                False,
                True,
                "gitleaks: need executable .bazel_env/bin/gitleaks or mise on PATH.",
            ),
            id="no-mise",
        ),
        pytest.param(
            (None, True, False, "gitleaks: need gitleaks pinned in mise.toml."),
            id="no-pin",
        ),
    ],
)
def test_hook(
    tmp_path: Path,
    config: Path,
    case: tuple[int | None, bool, bool, str | None],
    pinned_version: str,
) -> None:
    shim_mode, has_mise, pin_in_mise, expected_error = case
    shim = _prepare_checkout(tmp_path, pin_in_mise=pin_in_mise)
    path = tmp_path / "bin"
    pinned_gitleaks = tmp_path / "pinned-gitleaks"
    pinned_gitleaks.write_text(GITLEAKS_STUB)
    pinned_gitleaks.chmod(0o755)
    if has_mise:
        mise = path / "mise"
        mise.write_text(MISE_STUB)
        mise.chmod(0o755)
    if shim_mode is not None:
        (tmp_path / shim).parent.mkdir(parents=True)
        (tmp_path / shim).write_text(GITLEAKS_STUB)
        (tmp_path / shim).chmod(shim_mode)

    message = tmp_path / "commit message.txt"
    message.write_text("test commit message\n")
    hooks = {
        hook["id"]: hook
        for repo in yaml.safe_load(config.read_text())["repos"]
        for hook in repo["hooks"]
    }
    common = ["--redact", "--no-banner", "--config"]
    invocations: list[tuple[str, list[str], list[str], list[str]]] = [
        ("gitleaks", [], ["git", "--pre-commit", "--staged", *common], []),
        (
            "gitleaks-commit-msg",
            [message.name],
            ["stdin", *common],
            ["test commit message"],
        ),
    ]
    for hook_id, extra, scan_args, scanned_input in invocations:
        hook = hooks[hook_id]
        assert hook["always_run"]
        captured_config = tmp_path / f"{hook_id}.toml"
        result = subprocess.run(
            [*shlex.split(hook["entry"]), *extra],
            cwd=tmp_path,
            env={
                "CAPTURE_CONFIG": str(captured_config),
                "EXPECTED_PIN": pinned_version,
                "PATH": str(path),
                "PINNED_GITLEAKS": str(pinned_gitleaks),
            },
            capture_output=True,
            text=True,
            check=False,
        )
        if expected_error:
            assert result.returncode == 1, result
            assert not result.stdout
            assert result.stderr.splitlines() == [expected_error]
            continue

        binary = shim if shim_mode == 0o755 else pinned_gitleaks
        assert result.returncode == 0, result
        assert not result.stderr
        launched, *output = result.stdout.splitlines()
        assert (tmp_path / launched).resolve() == (tmp_path / binary).resolve()
        config_arg = output[len(scan_args)]
        assert output == [*scan_args, config_arg, *scanned_input]
        expected_config = tomllib.loads((tmp_path / ".gitleaks.toml").read_text())
        assert config_arg == ".gitleaks.toml"
        assert tomllib.loads(captured_config.read_text()) == expected_config
