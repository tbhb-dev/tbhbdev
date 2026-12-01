lazy from pathlib import Path

import pytest

from tbhbdev.loop_conform import checks_kit

FILES = [
    "README.md",
    "model/gft.json",
    "model/fault-tree.json",
    "analysis/stpa.json",
    "analysis/fmea.json",
    "tests/expected-fails.txt",
    "tools/check_all.sh",
]


def write_kit(root: Path, describes: str = "loop=1.2.0") -> Path:
    for name in FILES:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")
    (root / "README.md").write_text(f"# Kit\n\nDescribes: {describes}\n")
    return root


@pytest.fixture
def kit(tmp_path: Path) -> Path:
    return write_kit(tmp_path)


def test_k1_passes_for_a_complete_kit(kit: Path) -> None:
    assert checks_kit.k1(kit).status == "PASS"


@pytest.mark.parametrize("missing", FILES)
def test_k1_fails_and_names_a_missing_file(kit: Path, missing: str) -> None:
    (kit / missing).unlink()
    result = checks_kit.k1(kit)
    assert result.status == "FAIL"
    assert missing in result.reason


def stub_exit(monkeypatch: pytest.MonkeyPatch, exit_code: int) -> None:
    def run_script(_script: Path) -> int:
        return exit_code

    monkeypatch.setattr(checks_kit, "run_script", run_script)


def test_k2_passes_on_exit_zero(kit: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stub_exit(monkeypatch, 0)
    assert checks_kit.k2(kit).status == "PASS"


def test_k2_skips_on_exit_124(kit: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stub_exit(monkeypatch, 124)
    assert checks_kit.k2(kit).status == "SKIP"


def test_k2_fails_on_any_other_exit(kit: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stub_exit(monkeypatch, 3)
    result = checks_kit.k2(kit)
    assert result.status == "FAIL"
    assert "3" in result.reason


def test_k2_fails_when_the_check_is_missing(kit: Path) -> None:
    (kit / "tools/check_all.sh").unlink()
    assert checks_kit.k2(kit).status == "FAIL"


def test_k3_passes_when_every_running_version_is_described(tmp_path: Path) -> None:
    kit = write_kit(tmp_path, describes="loop=1.2.0 tool=0.4.1")
    assert checks_kit.k3(kit, ["loop=1.2.0", "tool=0.4.1"]).status == "PASS"


def test_k3_fails_on_a_version_mismatch(kit: Path) -> None:
    result = checks_kit.k3(kit, ["loop=1.3.0"])
    assert result.status == "FAIL"
    assert "loop" in result.reason


def test_k3_fails_when_the_name_is_not_described(kit: Path) -> None:
    assert checks_kit.k3(kit, ["other=1.0.0"]).status == "FAIL"


def test_k3_fails_without_a_describes_line(kit: Path) -> None:
    (kit / "README.md").write_text("# Kit\n")
    assert checks_kit.k3(kit, ["loop=1.2.0"]).status == "FAIL"


def test_k3_skips_without_a_running_version(kit: Path) -> None:
    assert checks_kit.k3(kit, []).status == "SKIP"
