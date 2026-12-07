"""Check that design_report runs apidiff on config and support modules."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


def _write_go_module(root: Path, module_path: str, source: str) -> None:
    module_dir = root / module_path
    module_dir.mkdir(parents=True, exist_ok=True)
    (module_dir / "go.mod").write_text(
        f"module go.tbhb.dev/tbhbdev/{module_path}\n\ngo 1.27\n",
        encoding="utf-8",
    )
    (module_dir / "pkg.go").write_text(source, encoding="utf-8")


def _go_env(tmp_path: Path, gometrics: str) -> dict[str, str]:
    runfiles = next(
        p for p in Path(__file__).absolute().parents if p.name.endswith(".runfiles")
    )
    go_bin = next(runfiles.glob("*/bin/go"))
    goroot = str(go_bin.resolve().parent.parent)
    return {
        **os.environ,
        "DESIGN_REPORT_APIDIFF": gometrics,
        "GOCACHE": str(tmp_path / "gocache"),
        "GOFLAGS": "-mod=mod",
        "GOPATH": str(tmp_path / "gopath"),
        "GOPROXY": "off",
        "GOROOT": goroot,
        "GOTOOLCHAIN": "local",
        "PATH": f"{go_bin.resolve().parent}{os.pathsep}{os.environ['PATH']}",
    }


def test_design_report_runs_apidiff_on_config_and_support(tmp_path: Path) -> None:
    report_tool = shutil.which("design_report")
    gometrics = shutil.which("gometrics")
    assert report_tool is not None
    assert gometrics is not None

    base = tmp_path / "base"
    head = tmp_path / "head"
    for root in (base, head):
        (root / "src").mkdir(parents=True)
        (root / "tests").mkdir(parents=True)

    _write_go_module(
        base,
        "factory/config",
        "package config\n\nfunc Load(name string) error { return nil }\n",
    )
    _write_go_module(
        head,
        "factory/config",
        (
            "package config\n\n"
            "func Load(name string, strict bool) error { return nil }\n"
            'func Added() string { return "" }\n'
        ),
    )
    _write_go_module(
        base,
        "factory/support",
        'package support\n\nfunc Helper() string { return "" }\n',
    )
    _write_go_module(
        head,
        "factory/support",
        (
            "package support\n\n"
            'func Helper() string { return "" }\n'
            "func NewHelper() int { return 0 }\n"
        ),
    )

    result = subprocess.run(
        [report_tool, str(base), str(head)],
        cwd=tmp_path,
        env=_go_env(tmp_path, gometrics),
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr

    output = result.stdout
    assert "## Exported API changes" in output
    assert "<code>factory/config</code>" in output
    assert "<code>factory/support</code>" in output

    _, _, api_section = output.partition("## Exported API changes")
    config_section, _, support_section = api_section.partition(
        "<code>factory/support</code>"
    )
    breaking, _, additions = config_section.partition("Additions (compatible):")
    assert "func config.Load" in breaking or "Load" in breaking
    assert "Added" in additions
    assert "Additions (compatible):" in support_section
    assert "NewHelper" in support_section


def test_design_report_skips_unreleased_support_module(tmp_path: Path) -> None:
    report_tool = shutil.which("design_report")
    gometrics = shutil.which("gometrics")
    assert report_tool is not None
    assert gometrics is not None

    base = tmp_path / "base"
    head = tmp_path / "head"
    for root in (base, head):
        (root / "src").mkdir(parents=True)
        (root / "tests").mkdir(parents=True)

    _write_go_module(
        base,
        "factory/config",
        "package config\n\nfunc Load(name string) error { return nil }\n",
    )
    _write_go_module(
        head,
        "factory/config",
        (
            "package config\n\n"
            "func Load(name string) error { return nil }\n"
            "func Added() {}\n"
        ),
    )
    _write_go_module(
        head,
        "factory/support",
        "package support\n\nfunc NewHelper() {}\n",
    )

    result = subprocess.run(
        [report_tool, str(base), str(head)],
        cwd=tmp_path,
        env=_go_env(tmp_path, gometrics),
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "<code>factory/config</code>" in result.stdout
    assert "<code>factory/support</code>" not in result.stdout


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))
