# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Exercise script placement decisions with supplied file state."""

from tbhbdev.guard.scripts.decision import refusal, under, valid_name
from tbhbdev.guard.scripts.paths import Place

NEW = "2026-11-09-coord-foo.sh"


def test_valid_name_unit() -> None:
    assert valid_name(NEW)
    assert valid_name("2024-02-29-a-b.v1.sh")
    assert not valid_name("2025-02-29-a-b.sh")
    assert not valid_name("2026-11-09-ab.sh")
    assert not valid_name("2026-11-31-a-b.sh")
    assert not valid_name("2026-12-01-a-b.sh\n")


def test_under() -> None:
    assert under("/a/b", "/a")
    assert under("/a", "/a")
    assert not under("/ab", "/a")
    assert not under("/a", "/a/b")
    assert under("/a/b", "/a/")
    assert not under("/", "/a")
    assert under("/a", "/")
    assert under("/aX/b", "/aX")
    assert not under("/a/b", "/aX")


def test_script_policy_uses_supplied_file_state() -> None:
    place = Place("/example/work", "/example", None)
    work = place.write("tool.sh")
    assert refusal(work, place, exists=False, names=["repo"]) is None
    assert refusal(work, place, exists=False, names=["work", "drafts"]) is not None

    handoff = place.write("~/.local/libexec/tbhb/2026-11-11-owner-tool.py")
    assert refusal(handoff, place, exists=False, names=None) is None
    assert refusal(handoff, place, exists=True, names=None) is not None


def test_each_refusal_names_its_rule() -> None:
    place = Place("/example/work", "/example", None)
    libexec = "~/.local/libexec/tbhb/"
    drafts = place.write("tool.sh")
    handoff = place.write(f"{libexec}2026-11-11-owner-tool.py")
    badname = place.write(f"{libexec}tool.sh")
    shebang = place.write(f"{libexec}2026-11-11-owner-tool.py", first_line="#!x")
    stray = place.write("/example/tool.sh")
    rules = [
        refusal(drafts, place, exists=False, names=["drafts"]),
        refusal(handoff, place, exists=True, names=None),
        refusal(badname, place, exists=False, names=None),
        refusal(shebang, place, exists=False, names=None),
        refusal(stray, place, exists=False, names=None),
    ]
    assert [r.rule for r in rules if r] == [
        "script-drafts-repo",
        "script-exists",
        "script-name",
        "script-shebang",
        "script-location",
    ]


def test_uv_project_files_and_shebangs() -> None:
    place = Place("/example/work", "/example", None)
    libexec = "~/.local/libexec/tbhb/"
    uv = (
        "#!/usr/bin/env -S uv run --no-sync --project ${HOME}/.local/libexec/tbhb"
        " --python 3.15 python -I"
    )
    for name in ("pyproject.toml", "uv.lock", ".python-version", ".venv/bin/x.py"):
        assert (
            refusal(place.write(libexec + name), place, exists=False, names=None)
            is None
        )
    for name in ("setup.cfg", "sub/uv.lock", "README.md"):
        write = place.write(libexec + name)
        assert refusal(write, place, exists=False, names=None) is not None
    script = f"{libexec}2026-11-11-owner-tool.py"
    for line in (uv, "#!/usr/bin/env -S python3 -I"):
        write = place.write(script, first_line=line)
        assert refusal(write, place, exists=False, names=None) is None
    write = place.write(script, first_line=uv + " -x")
    assert refusal(write, place, exists=False, names=None) is not None


def test_only_the_lock_file_may_be_overwritten() -> None:
    place = Place("/example/work", "/example", None)
    libexec = "~/.local/libexec/tbhb/"
    lock = place.write(libexec + "uv.lock")
    assert refusal(lock, place, exists=True, names=None) is None
    for name in ("pyproject.toml", ".python-version", "2026-11-11-owner-tool.py"):
        write = place.write(libexec + name)
        assert refusal(write, place, exists=True, names=None) is not None
