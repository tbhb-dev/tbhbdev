# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Validate standard and arc42 Markdown pages against schemas/docs.cue."""

import argparse
import json
import os
import re
import shutil
import subprocess  # nosec B404
import sys
import tempfile
from pathlib import Path
from typing import cast
from urllib.parse import unquote, urlsplit

import yaml

SCHEMA = Path(__file__).resolve().parent / "schemas" / "docs.cue"
FM_RE = re.compile(r"\A---\n(.*?)\n---[ \t]*(?:\n|$)", re.DOTALL)
FENCE_RE = re.compile(r"^(`{3,}|~{3,})")
INLINE_RE = re.compile(r"(`+)(?!`)(.*?)(?<!`)\1(?!`)", re.DOTALL)
LINK_RE = re.compile(r"!?\[[^\]\n]*\]\(\s*([^)\s]+)")
SEC_RE = re.compile(r"^(0[1-9]|1[0-2])-[a-z0-9]+(?:-[a-z0-9]+)*\.md$")
STD_H2 = ["Purpose", "Scope", "Rules", "How it's checked", "Exceptions", "Related"]
COLS = ["id", "level", "rule", "reason", "enforced_by"]
INDEXES = {"README.md", "index.md"}


def _strip_code(text: str) -> str:
    out: list[str] = []
    fence: str | None = None
    for line in text.splitlines():
        m = FENCE_RE.match(line.lstrip())
        if fence is None and m:
            fence = m.group(1)
            out.append("")
        elif fence is not None and line.lstrip().startswith(fence[0] * len(fence)):
            fence = None
            out.append("")
        else:
            out.append("" if fence is not None else INLINE_RE.sub("", line))
    return "\n".join(out)


def _split_fm(text: str) -> tuple[dict[str, object] | None, str, str | None]:
    m = FM_RE.match(text)
    if m is None:
        return None, text, None
    try:
        loaded = yaml.safe_load(m.group(1))
    except yaml.YAMLError as exc:
        return None, text[m.end() :], f"invalid YAML frontmatter: {exc}"
    if not isinstance(loaded, dict):
        return None, text[m.end() :], "frontmatter must be a YAML mapping"
    raw = cast("dict[object, object]", loaded)
    return {str(k): v for k, v in raw.items()}, text[m.end() :], None


def _headings(body: str) -> tuple[str, list[str]]:
    h1 = ""
    h2s: list[str] = []
    for line in _strip_code(body).splitlines():
        if line.startswith("# ") and not h1:
            h1 = line[2:].strip()
        elif line.startswith("## "):
            h2s.append(line[3:].strip())
    return h1, h2s


def _rule_row(line: str, cols: list[str]) -> dict[str, str] | None:
    cells = [c.strip().strip("`") for c in line.strip().strip("|").split("|")]
    if all(set(c) <= {"-", ":"} and c for c in cells):
        return None
    if len(cells) >= len(COLS) and cols[: len(COLS)] == COLS:
        return dict(zip(COLS, cells[: len(COLS)], strict=True))
    return None


def _rules(body: str) -> list[dict[str, str]]:
    in_rules = False
    cols: list[str] = []
    rules: list[dict[str, str]] = []
    for line in body.splitlines():
        if line.startswith("## "):
            in_rules = line[3:].strip() == "Rules"
        elif in_rules and line.strip().startswith("|"):
            if not cols:
                cols = [
                    c.strip().strip("`").lower()
                    for c in line.strip().strip("|").split("|")
                ]
            elif row := _rule_row(line, cols):
                rules.append(row)
    return rules


def _links(root: Path, page: Path, body: str) -> list[str]:
    errs: list[str] = []
    for m in LINK_RE.finditer(_strip_code(body)):
        dest = m.group(1).strip("<>")
        parsed = urlsplit(dest)
        if parsed.scheme or parsed.netloc or not parsed.path:
            continue
        target = (page.parent / unquote(parsed.path)).resolve()
        if not target.is_relative_to(root.resolve()):
            errs.append(f"{page.relative_to(root)}: link escapes root: {dest}")
        elif not target.exists():
            errs.append(f"{page.relative_to(root)}: broken link: {dest}")
    return errs


def _cue_vet(defn: str, data: dict[str, object], *, req_cue: bool) -> str | None:
    cue = shutil.which("cue")
    if cue is None:
        return "cue binary not found on PATH" if req_cue else None
    env = {
        **os.environ,
        "CUE_CACHE_DIR": os.environ.get("CUE_CACHE_DIR", tempfile.gettempdir()),
    }
    with tempfile.NamedTemporaryFile(
        "w", suffix=".json", encoding="utf-8", delete=False
    ) as f:
        json.dump(data, f, default=str)
        tmp = Path(f.name)
    try:
        p = subprocess.run(  # nosec B603  # noqa: S603
            [cue, "vet", "-c", "-d", defn, str(SCHEMA), str(tmp)],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
    finally:
        tmp.unlink(missing_ok=True)
    return (
        f"CUE {defn} failed: {p.stderr.strip() or p.stdout.strip()}"
        if p.returncode
        else None
    )


def _check_std(root: Path, page: Path, text: str, *, req_cue: bool) -> list[str]:
    rel = str(page.relative_to(root))
    fm, body, err = _split_fm(text)
    if err or fm is None:
        return [f"{rel}: {err or 'missing YAML frontmatter'}"]
    title, h2s = _headings(body)
    if h2s != STD_H2:
        return [f"{rel}: headings must be {STD_H2}, got {h2s}"]
    rules = _rules(body)
    errs = [f"{rel}: missing rules table"] if not rules else []
    seen: set[str] = set()
    std_id = str(fm.get("id", ""))
    for r in rules:
        rid = r["id"]
        if rid in seen:
            errs.append(f"{rel}: duplicate rule id {rid}")
        seen.add(rid)
        if std_id and not rid.startswith(f"{std_id}-"):
            errs.append(f"{rel}: rule id {rid} must start with {std_id}-")
    payload: dict[str, object] = {
        "frontmatter": fm,
        "title": title,
        "headings": h2s,
        "rules": rules,
    }
    if cue_err := _cue_vet("#StandardPage", payload, req_cue=req_cue):
        errs.append(f"{rel}: {cue_err}")
    return errs + _links(root, page, body)


def _check_arc42(root: Path, page: Path, text: str, *, req_cue: bool) -> list[str]:
    rel = str(page.relative_to(root))
    fm, body, err = _split_fm(text)
    if err:
        return [f"{rel}: {err}"]
    title, _ = _headings(body)
    body_txt = "\n".join(x for x in body.splitlines() if not x.startswith("# ")).strip()
    data: dict[str, object] = {"title": title, "body": body_txt}
    if fm is not None:
        data["frontmatter"] = fm
    errs: list[str] = []
    if sm := SEC_RE.match(page.name):
        num = int(sm.group(1))
        data["section"] = num
        if not re.match(rf"^{num}(?:\.|\s|$)", title):
            errs.append(f"{rel}: H1 '{title}' must start with section {num}")
    if cue_err := _cue_vet("#Arc42Page", data, req_cue=req_cue):
        errs.append(f"{rel}: {cue_err}")
    return errs + _links(root, page, body)


def _check_page(
    root: Path, page: Path, kind: str, seen: set[int], *, req_cue: bool
) -> list[str]:
    text = page.read_text(encoding="utf-8")
    if page.name in INDEXES:
        return _links(root, page, text)
    if kind == "standard":
        return _check_std(root, page, text, req_cue=req_cue)
    if sm := SEC_RE.match(page.name):
        seen.add(int(sm.group(1)))
    return _check_arc42(root, page, text, req_cue=req_cue)


def check_tree(
    root: Path,
    kind: str,
    *,
    require_all_sections: bool = True,
    require_cue: bool = False,
) -> list[str]:
    """Validate all Markdown pages under root for the given documentation kind."""
    pages = sorted(p for p in root.rglob("*.md") if p.is_file())
    if not pages:
        return ["no Markdown files found"]
    errs: list[str] = []
    seen: set[int] = set()
    for page in pages:
        errs.extend(_check_page(root, page, kind, seen, req_cue=require_cue))
    if kind == "arc42" and require_all_sections:
        errs.extend(
            f"missing arc42 section {n:02d}-*.md" for n in range(1, 13) if n not in seen
        )
    return errs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--kind", choices=("standard", "arc42"), required=True)
    ap.add_argument(
        "--require-all-sections", action=argparse.BooleanOptionalAction, default=True
    )
    ap.add_argument("--require-cue", action="store_true")
    ap.add_argument("root", nargs="?", default=".")
    a = ap.parse_args(argv)
    errs = check_tree(
        Path(a.root),
        a.kind,
        require_all_sections=a.require_all_sections,
        require_cue=a.require_cue,
    )
    for e in errs:
        sys.stderr.write(f"{e}\n")
    return 1 if errs else 0


if __name__ == "__main__":
    raise SystemExit(main())
