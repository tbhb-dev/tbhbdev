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

SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "docs.cue"
FRONTMATTER_RE = re.compile(r"\A---\n(.*?)\n---[ \t]*(?:\n|$)", re.DOTALL)
FENCE_RE = re.compile(r"^(`{3,}|~{3,})")
INLINE_CODE_RE = re.compile(r"(`+)(?!`)(.*?)(?<!`)\1(?!`)", re.DOTALL)
LINK_RE = re.compile(r"!?\[[^\]\n]*\]\(\s*([^)\s]+)")
SECTION_FILE_RE = re.compile(r"^(0[1-9]|1[0-2])-[a-z0-9]+(?:-[a-z0-9]+)*\.md$")
STANDARD_HEADINGS = [
    "Purpose",
    "Scope",
    "Rules",
    "How it's checked",
    "Exceptions",
    "Related",
]
RULE_COLUMNS = ["id", "level", "rule", "reason", "enforced_by"]
INDEX_NAMES = {"README.md", "index.md"}


def _strip_code(text: str) -> str:
    """Blank out fenced code blocks and inline code spans."""
    lines: list[str] = []
    fence: str | None = None
    for line in text.splitlines():
        match = FENCE_RE.match(line.lstrip())
        if fence is None and match:
            fence = match.group(1)
            lines.append("")
        elif fence is not None and line.lstrip().startswith(fence[0] * len(fence)):
            fence = None
            lines.append("")
        else:
            lines.append("" if fence is not None else INLINE_CODE_RE.sub("", line))
    return "\n".join(lines)


def _split_frontmatter(text: str) -> tuple[dict[str, object] | None, str, str | None]:
    """Return (frontmatter_dict, body, error)."""
    match = FRONTMATTER_RE.match(text)
    if match is None:
        return None, text, None
    try:
        loaded = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        return None, text[match.end() :], f"invalid YAML frontmatter: {exc}"
    if not isinstance(loaded, dict):
        return None, text[match.end() :], "frontmatter must be a YAML mapping"
    raw = cast("dict[object, object]", loaded)
    return {str(k): v for k, v in raw.items()}, text[match.end() :], None


def _extract_headings(body: str) -> tuple[str, list[str]]:
    """Return (first_h1, list_of_h2_headings) outside code fences."""
    h1 = ""
    h2s: list[str] = []
    for line in _strip_code(body).splitlines():
        if line.startswith("# ") and not h1:
            h1 = line[2:].strip()
        elif line.startswith("## "):
            h2s.append(line[3:].strip())
    return h1, h2s


def _parse_rule_row(line: str, headers: list[str]) -> dict[str, str] | None:
    cells = [c.strip().strip("`") for c in line.strip().strip("|").split("|")]
    if all(set(c) <= {"-", ":"} and c for c in cells):
        return None
    if len(cells) >= len(RULE_COLUMNS) and headers[: len(RULE_COLUMNS)] == RULE_COLUMNS:
        return dict(zip(RULE_COLUMNS, cells[: len(RULE_COLUMNS)], strict=True))
    return None


def _extract_rules(body: str) -> list[dict[str, str]]:
    """Extract rule rows from the Markdown table under ## Rules."""
    in_rules = False
    headers: list[str] = []
    rules: list[dict[str, str]] = []
    for line in body.splitlines():
        if line.startswith("## "):
            in_rules = line[3:].strip() == "Rules"
            continue
        if not in_rules or not line.strip().startswith("|"):
            continue
        if not headers:
            headers = [
                c.strip().strip("`").lower() for c in line.strip().strip("|").split("|")
            ]
            continue
        row = _parse_rule_row(line, headers)
        if row is not None:
            rules.append(row)
    return rules


def _check_links(root: Path, page: Path, body: str) -> list[str]:
    """Verify relative file links resolve inside root."""
    errors: list[str] = []
    for match in LINK_RE.finditer(_strip_code(body)):
        dest = match.group(1).strip("<>")
        parsed = urlsplit(dest)
        if parsed.scheme or parsed.netloc or not parsed.path:
            continue
        target = (page.parent / unquote(parsed.path)).resolve()
        try:
            target.relative_to(root.resolve())
        except ValueError:
            errors.append(f"{page.relative_to(root)}: link escapes root: {dest}")
            continue
        if not target.exists():
            errors.append(f"{page.relative_to(root)}: broken link: {dest}")
    return errors


def _cue_vet(
    definition: str, payload: dict[str, object], *, require_cue: bool
) -> str | None:
    """Validate payload against SCHEMA_PATH using cue vet."""
    cue_bin = shutil.which("cue")
    if cue_bin is None:
        return "cue binary not found on PATH" if require_cue else None
    env = dict(os.environ)
    env.setdefault("CUE_CACHE_DIR", tempfile.gettempdir())
    with tempfile.NamedTemporaryFile(
        "w", suffix=".json", encoding="utf-8", delete=False
    ) as tmp:
        json.dump(payload, tmp, default=str)
        tmp_path = Path(tmp.name)
    try:
        proc = subprocess.run(  # nosec B603  # noqa: S603
            [cue_bin, "vet", "-c", "-d", definition, str(SCHEMA_PATH), str(tmp_path)],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
    finally:
        tmp_path.unlink(missing_ok=True)
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip()
        return f"CUE {definition} validation failed: {detail}"
    return None


def _check_standard_page(
    root: Path, page: Path, text: str, *, require_cue: bool
) -> list[str]:
    rel = str(page.relative_to(root))
    fm, body, err = _split_frontmatter(text)
    if err:
        return [f"{rel}: {err}"]
    if fm is None:
        return [f"{rel}: missing YAML frontmatter"]
    title, headings = _extract_headings(body)
    if headings != STANDARD_HEADINGS:
        return [f"{rel}: headings must be {STANDARD_HEADINGS}, got {headings}"]
    rules = _extract_rules(body)
    errors: list[str] = []
    if not rules:
        errors.append(f"{rel}: missing rules table")
    seen_ids: set[str] = set()
    std_id = str(fm.get("id", ""))
    for rule in rules:
        rid = rule["id"]
        if rid in seen_ids:
            errors.append(f"{rel}: duplicate rule id {rid}")
        seen_ids.add(rid)
        if std_id and not rid.startswith(f"{std_id}-"):
            errors.append(f"{rel}: rule id {rid} must start with {std_id}-")
    cue_err = _cue_vet(
        "#StandardPage",
        {"frontmatter": fm, "title": title, "headings": headings, "rules": rules},
        require_cue=require_cue,
    )
    if cue_err:
        errors.append(f"{rel}: {cue_err}")
    return errors + _check_links(root, page, body)


def _check_arc42_page(
    root: Path, page: Path, text: str, *, require_cue: bool
) -> list[str]:
    rel = str(page.relative_to(root))
    fm, body, err = _split_frontmatter(text)
    if err:
        return [f"{rel}: {err}"]
    title, _ = _extract_headings(body)
    body_without_title = "\n".join(
        line for line in body.splitlines() if not line.startswith("# ")
    ).strip()
    payload: dict[str, object] = {"title": title, "body": body_without_title}
    if fm is not None:
        payload["frontmatter"] = fm
    errors: list[str] = []
    sec_match = SECTION_FILE_RE.match(page.name)
    if sec_match:
        sec_num = int(sec_match.group(1))
        payload["section"] = sec_num
        if not re.match(rf"^{sec_num}(?:\.|\s|$)", title):
            errors.append(f"{rel}: H1 '{title}' must start with section {sec_num}")
    cue_err = _cue_vet("#Arc42Page", payload, require_cue=require_cue)
    if cue_err:
        errors.append(f"{rel}: {cue_err}")
    return errors + _check_links(root, page, body)


def _check_page(
    root: Path,
    page: Path,
    kind: str,
    seen_sections: set[int],
    *,
    require_cue: bool,
) -> list[str]:
    text = page.read_text(encoding="utf-8")
    if page.name in INDEX_NAMES:
        return _check_links(root, page, text)
    if kind == "standard":
        return _check_standard_page(root, page, text, require_cue=require_cue)
    sec_match = SECTION_FILE_RE.match(page.name)
    if sec_match:
        seen_sections.add(int(sec_match.group(1)))
    return _check_arc42_page(root, page, text, require_cue=require_cue)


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
    errors: list[str] = []
    seen_sections: set[int] = set()
    for page in pages:
        errors.extend(
            _check_page(root, page, kind, seen_sections, require_cue=require_cue)
        )
    if kind == "arc42" and require_all_sections:
        errors.extend(
            f"missing arc42 section {num:02d}-*.md"
            for num in range(1, 13)
            if num not in seen_sections
        )
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=("standard", "arc42"), required=True)
    parser.add_argument(
        "--require-all-sections", action=argparse.BooleanOptionalAction, default=True
    )
    parser.add_argument("--require-cue", action="store_true")
    parser.add_argument("root", nargs="?", default=".")
    args = parser.parse_args(argv)
    errors = check_tree(
        Path(args.root),
        kind=args.kind,
        require_all_sections=args.require_all_sections,
        require_cue=args.require_cue,
    )
    for error in errors:
        sys.stderr.write(f"{error}\n")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
