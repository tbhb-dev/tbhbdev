"""Validate launch briefs and schemas."""

import json
import re
import unicodedata
from typing import TYPE_CHECKING

from tbhbdev.agent.decisions import request
from tbhbdev.agent.driver.decisions.credentials import check_secret
from tbhbdev.agent.model import Invalid, Profile
from tbhbdev.support import preflight_policy

if TYPE_CHECKING:
    import argparse


COMMAND_ARGS = r"[^`\n;&|]*"

NEGATION = re.compile(
    r"(?<![\w-])(?:never|no|not|don['\u2019]t|without|avoid|forbidden)\b"
)

CLAUSE_END = re.compile(r"[.;:\n]")

# Text inside a fenced block labelled `issue` quotes an issue; it is not addressed
# to the run.
ISSUE_BLOCK = re.compile(r"```issue\b.*?```", re.DOTALL)

# A `### <slug>` header opens a quoted issue that runs to the next header of the
# same or a higher level, or to the end of the brief.
# Accepted security debt: this rule is narrower than the check it feeds. Any
# update phrase inside such a block passes the brief check, even a real update
# instruction, because the block is dropped before the check reads it. Undo:
# revert the commit that added this rule (12d5659e).
ISSUE_SECTION = re.compile(
    r"^### [a-z0-9][a-z0-9._-]*[ \t]*$.*?(?=^#{1,3} |\Z)", re.DOTALL | re.MULTILINE
)

QUOTED_ISSUE = re.compile(
    f"{ISSUE_BLOCK.pattern}|{ISSUE_SECTION.pattern}", re.DOTALL | re.MULTILINE
)

DESCRIBES = re.compile(
    r"\b(?:rules?|guards?|forbids?|refuses?|rejects?|blocks?|bans?|quotes?|quoted"
    r"|describes?|described|mentions?|matches)\b"
)

ORDERS = re.compile(r"\b(?:use|run|pass|add|append|apply|set|try)\b")

SKIP_FLAG = r"(?<![\w-])--no-verify(?![-\w])"

PROSE_BREAK = re.compile(r"\n(?=\n|[#>]|```|~~~|[-*+] |\d+[.)] )")

# A description can wrap before the flag, so only a structural break ends it.
DESCRIPTION_END = re.compile(rf"[.;:]|{PROSE_BREAK.pattern}")

OTHER_TRAILER_OMISSION = re.compile(
    r"\b(?:no|without) (?:an? |the )?[`\"']?(?:signed-off-by|co-authored-by)[`\"']?,"
)

BRANCH_INSTRUCTION = re.compile(
    rf"(?:\bgit (?:checkout(?: -[bB]|(?!{COMMAND_ARGS} --(?: |$)))"
    r"|switch(?: -[cC])?|branch) "
    rf"|\bgit worktree add{COMMAND_ARGS}? -[bB] "
    r"|\b(?:create|switch to|check out|commit on|work on) "
    r"(?:a |the )?branch (?:named )?)"
    r"[`\"']?([^\s`\"';&|<>()]+)",
    re.IGNORECASE,
)

# A period can be part of a branch name or punctuation after a ref.
REF_START = r"(?<![\w./@+-])"

REF_END = r"(?=\.*(?:$|[\s`\"'(),;:<>\]]))"

BRANCH_REF = r"[A-Za-z0-9._/-]*[A-Za-z0-9_/-]"

SHORT_AGENT_REF = rf"agent/{BRANCH_REF}{REF_END}"

AGENT_BRANCH_MENTION = re.compile(rf"{REF_START}{SHORT_AGENT_REF}")

_PROMPT_REF = re.compile(
    rf"{REF_START}refs/(?:pull/[0-9]+/head|heads/{BRANCH_REF}){REF_END}"
)

_REF_USE = re.compile(
    r"\b(?:(?i:use|reuse|fetch|ref|start from|check out|switch to"
    r"|git (?:checkout|switch|show|merge|rebase)) "
    r"|(?i:git fetch) \S+ )[\[(`\"']?"
    rf"({SHORT_AGENT_REF})"
)

_UPDATE = re.compile(
    r"\b(?:(?i:update|push (?:\w+ )?to) "
    r"(?:(?i:a|the|this|its|current|existing|branch) )*"
    r"|(?i:git push) [^\s`]+ (?:[^\s`:]+:)?)"
    rf"(?:[`\"']?(refs/heads/{BRANCH_REF}{REF_END}|{SHORT_AGENT_REF})"
    r"|(?i:(?:PR|pull request)(?: #\d+)? (?:head|branch))\b)"
)


def normalize(text: str) -> str:
    """Fold Unicode, whitespace and case for every textual comparison."""
    return " ".join(unicodedata.normalize("NFKC", text).split()).casefold()


def without_quoted_issues(text: str) -> str:
    """Drop quoted issue blocks, which are not addressed to the run."""
    return QUOTED_ISSUE.sub("\n", text)


def prohibiting(text: str, start: int) -> bool:
    """Look for a prohibition before the instruction in the same clause."""
    clause = CLAUSE_END.split(text[:start])[-1]
    clause = OTHER_TRAILER_OMISSION.sub("", normalize(clause))
    return NEGATION.search(clause) is not None


def describing(content: str, start: int) -> bool:
    """Tell a quote or description of the skip flag from an order to use it."""
    if any(
        block.start() < start < block.end() for block in ISSUE_BLOCK.finditer(content)
    ):
        return True
    clause = normalize(DESCRIPTION_END.split(content[:start])[-1])
    return DESCRIBES.search(clause) is not None and ORDERS.search(clause) is None


def skip_flags_described(text: str) -> bool:
    """Tell whether every unprohibited skip flag in the text is only described."""
    lines = "\n".join(normalize(line) for line in text.splitlines())
    found = [
        match.start()
        for match in re.finditer(SKIP_FLAG, lines)
        if not prohibiting(lines, match.start())
    ]
    return bool(found) and all(describing(lines, start) for start in found)


def _instructed_branches(text: str) -> list[str]:
    """Collect branches from affirmative instructions."""
    branches = []
    for match in BRANCH_INSTRUCTION.finditer(text):
        branch = match[1].rstrip(".,")
        if branch.startswith("-") or prohibiting(text, match.start()):
            continue
        branches.append(branch)
    return branches


def branch_warnings(
    text: str,
    run: str | None = None,
    *,
    fetch_refs: tuple[str, ...] = (),
    ignored_refs: tuple[str, ...] = (),
) -> list[str]:
    """Warn about foreign branch instructions and unfetched agent branch mentions."""
    text = "\n".join(
        " ".join(line.split())
        for line in unicodedata.normalize("NFKC", text).splitlines()
    )
    allowed = "agent/" if run is None else f"agent/{run}"
    branches = _instructed_branches(text)
    if run is not None:
        branches.extend(
            branch
            for branch in AGENT_BRANCH_MENTION.findall(text)
            if f"refs/heads/{branch}" not in fetch_refs
        )
    warnings = []
    for branch in dict.fromkeys(branches):
        allowed_branch = (
            branch.startswith(allowed) if run is None else branch == allowed
        )
        if (
            allowed_branch
            or branch in ignored_refs
            or f"refs/heads/{branch}" in ignored_refs
        ):
            continue
        warnings.append(f"use the launcher branch {allowed} instead of {branch}")
    return warnings


def unfetched_prompt_refs(prompt: str, fetch_refs: list[str]) -> list[str]:
    """Return valid refs missing from the fetch list in order of first mention."""
    return [
        ref
        for ref in dict.fromkeys(_PROMPT_REF.findall(prompt))
        if ref not in fetch_refs and request.valid_fetch_ref(ref)
    ]


def malformed_prompt_refs(prompt: str) -> tuple[str, ...]:
    """Return malformed full ref names recognized in the prompt."""
    return tuple(
        ref
        for ref in dict.fromkeys(_PROMPT_REF.findall(prompt))
        if not request.valid_fetch_ref(ref)
    )


def _instructions(pattern: re.Pattern[str], prose: str) -> list[str | None]:
    return [
        match[1]
        for match in pattern.finditer(prose)
        if not prohibiting(prose, match.start())
    ]


def _unfetched_explicit_refs(
    prompt: str, named_refs: list[str | None], fetch_refs: list[str]
) -> list[str]:
    explicit = [
        ref
        for ref in _PROMPT_REF.findall(prompt)
        if ref.startswith(("refs/pull/", "refs/heads/agent/"))
    ]
    explicit.extend(
        f"refs/heads/{ref}" for ref in named_refs if ref and ref.startswith("agent/")
    )
    return [
        ref
        for ref in dict.fromkeys(explicit)
        if ref not in fetch_refs and request.valid_fetch_ref(ref)
    ]


def prompt_launch_problems(
    prompt: str, profile: Profile, fetch_refs: list[str], start_ref: str | None
) -> list[str]:
    """Check explicit ref uses and branch update instructions in a launch brief."""
    # Quoted issue text is not an instruction, so the checks below skip it.
    prompt = without_quoted_issues(prompt)
    # Fold line wraps within a paragraph without changing ref case.
    prose = "\n".join(" ".join(block.split()) for block in PROSE_BREAK.split(prompt))
    updates = [
        target
        for target in _instructions(_UPDATE, prose)
        if target is None
        or request.valid_fetch_ref(f"refs/heads/{target.removeprefix('refs/heads/')}")
    ]
    named_refs = _instructions(_REF_USE, prose) + updates
    problems = [
        f"the brief names {ref}. Add `--fetch-ref {ref}`"
        for ref in _unfetched_explicit_refs(prompt, named_refs, fetch_refs)
    ]
    if profile is Profile.BUILD and start_ref is None and updates:
        target = updates[0] or "<branch>"
        ref = f"refs/heads/{target.removeprefix('refs/heads/')}"
        problems.append(
            "the brief asks to update a PR branch. "
            f"Use `--fetch-ref {ref} --start-ref {ref}`"
        )
    if profile is Profile.BUILD:
        problems.extend(_push_gate_problems(prose))
    return problems


_REQUIRED_STAGE = "|".join(
    re.escape(stage) for stage in preflight_policy.REQUIRED_STAGES
)
# A negation or "skip" before a required stage in one clause reads as an
# instruction to skip that stage, and a table row is a clause of its own.
# Only these readings describe instead, so the check lets them through.
_CLAUSE = re.compile(r"(?:[^.;:|]|\|(?!\s*\|))+")
_SKIP_WORD = re.compile(rf"{NEGATION.pattern}|\bskip\b", re.IGNORECASE)
# A stage name inside another word, as in `Gazelle-generated` or the directive
# `gazelle:resolve`, is no stage.
_STAGE_WORD = re.compile(
    rf"(?<![\w@+-])(?:{_REQUIRED_STAGE})(?![\w-]|:\w)", re.IGNORECASE
)
# A code span or an aside that names something, such as `no single tsx block`,
# holds more than one word, and no verb that would make it an order.
_ORDER_WORD = re.compile(
    r"\b(?:do|does|run|runs|ran|running|pass|use|execute|bother|need|needs)\b",
    re.IGNORECASE,
)
_SENTENCE_BREAK = re.compile(r"[.;:!?](?:\s|$)")
# "CI did not pass prose" says what happened, unless the paragraph goes on
# to push anyway or the clause makes it a condition.
_PAST = re.compile(r"(?<!\byou )\bdid $", re.IGNORECASE)
_HAS_NO_ONE_THAT = re.compile(r"\bhas $")
_NO_ONE_THAT = re.compile(r"no \w+ (?:that|which|who)\b", re.IGNORECASE)
_CONDITION = re.compile(
    r"\b(?:if|unless|even|whether|when|once|until|though|although)\b", re.IGNORECASE
)
_ANYWAY = re.compile(r"\b(?:but|anyway|still|regardless|push)\b", re.IGNORECASE)
# The answer to a finding of a brief's prior work.
_NOT_RELEVANT = re.compile(r"not relevant, because ", re.IGNORECASE)


def _names_something(block: str, word: re.Match[str], stage: re.Match[str]) -> bool:
    before = block[: word.start()]
    # Both spans can hold a file name with a period, so count from the start
    # of the paragraph.
    for opener, closer, inside in (
        ("`", "`", before.count("`") % 2 == 1),
        ("(", ")", before.count("(") > before.count(")")),
    ):
        end = block.find(closer, word.end())
        span = block[before.rfind(opener) + 1 : end]
        if (
            inside
            and word.end() <= end < stage.start()
            and len(span.split()) > 1
            and not _ORDER_WORD.search(span)
            and not _SENTENCE_BREAK.search(span)
        ):
            return True
    return False


def _describes(
    word: re.Match[str], block: str, clause: re.Match[str], stage: re.Match[str]
) -> bool:
    before = block[clause.start() : word.start()]
    between = block[word.start() : stage.start()]
    plain = not _ANYWAY.search(block) and not _CONDITION.search(before)
    return (
        _names_something(block, word, stage)
        or (plain and bool(_PAST.search(before)))
        or (
            plain
            and bool(_HAS_NO_ONE_THAT.search(before))
            and bool(_NO_ONE_THAT.match(between))
        )
        or (not before.strip() and bool(_NOT_RELEVANT.match(between)))
    )


def _skips_required_stage(prose: str) -> bool:
    for block in prose.split("\n"):
        stages = list(_STAGE_WORD.finditer(block))
        for clause in _CLAUSE.finditer(block):
            for word in _SKIP_WORD.finditer(block, clause.start(), clause.end()):
                for stage in stages:
                    inside = word.end() <= stage.start() < clause.end()
                    if inside and not _describes(word, block, clause, stage):
                        return True
    return False


_PUSH_BEFORE_CHECKS = re.compile(
    r"\bbefore running any wider checks\b"
    r"|\bpush\b[^.;:\n]*\bas soon as the first (?:tests|re-run)\b",
    re.IGNORECASE,
)
_STAGE_AFTER_PUSH = re.compile(
    rf"\bafter (?:the (?:first )?push|pushing)\b[^.;:\n]*\b(?:{_REQUIRED_STAGE})\b",
    re.IGNORECASE,
)


def _push_gate_problems(prose: str) -> list[str]:
    if (
        _skips_required_stage(prose)
        or _PUSH_BEFORE_CHECKS.search(prose)
        or _STAGE_AFTER_PUSH.search(prose)
    ):
        stages = ", ".join(preflight_policy.REQUIRED_STAGES)
        return [f"the brief contradicts the push gate: pass {stages} before every push"]
    return []


def check_schema(schema: str) -> None:
    check_secret(schema, "schema")
    json.loads(schema)


# Accepted security debt: this check no longer refuses a brief that asks for a
# hook bypass, a hand-written identity trailer, a merge commit made without
# --no-commit, hook installation, or a push to main. Hooks and CI alone enforce
# against these: CI checks commit messages and runs gitleaks on every PR. A run
# that follows such a brief is caught only after it commits or pushes. Undo:
# revert the merge of #732 (18d13220).
def check_brief(prompt: str, args: argparse.Namespace) -> list[str]:
    check_secret(prompt, "brief")
    pinned_refs = (args.ref,) if args.ref and args.ref.startswith("refs/") else ()
    available_refs = [*args.fetch_ref, *pinned_refs]
    problems = prompt_launch_problems(
        prompt, Profile(args.profile), available_refs, args.start_ref
    )
    if problems:
        raise Invalid(
            "\n".join(f"{args.prompt_file}: {problem}" for problem in problems)
        )
    malformed_refs = malformed_prompt_refs(prompt)
    warnings = branch_warnings(
        prompt,
        run=args.name,
        fetch_refs=tuple(args.fetch_ref),
        ignored_refs=(*pinned_refs, *malformed_refs),
    )
    warnings.extend(f"malformed ref {ref!r} in the prompt" for ref in malformed_refs)
    warnings.extend(
        f"the prompt names {ref} but this launch has no --fetch-ref {ref}; "
        "a run whose mirror lacks it may end with no work"
        for ref in unfetched_prompt_refs(prompt, available_refs)
    )
    return warnings
