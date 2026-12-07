"""Find and fill the design report in a rendered review brief."""

import re

_PULL_REQUEST = re.compile(r"^Judge the evidence for (\S+)#(\d+)\.", re.MULTILINE)
_LOOP_HEADER = re.compile(
    r"\A# Review \S+#(\d+)(?:,| after a merge with )", re.MULTILINE
)
_NO_REPORT = re.compile(r"^No design report is available for \S+\.\n", re.MULTILINE)


def report_section(head: str, design_report: str | None) -> str:
    """The brief's design report lines for HEAD; None says no report exists."""
    if design_report is None:
        return f"No design report is available for {head}.\n"
    return f"Design report for {head}:\n{design_report}\n"


def pull_request_of(brief: str) -> int | None:
    """The pull request number a rendered review brief judges, if it names one."""
    found = _PULL_REQUEST.search(brief)
    if found:
        return int(found[2])
    loop = _LOOP_HEADER.match(brief)
    return int(loop[1]) if loop else None


def attach_report(brief: str, head: str, design_report: str | None) -> str:
    """BRIEF with the report section for HEAD; None says no report exists.

    A brief with the missing-report statement has it replaced when a report is
    found. A brief without one, such as the PR loop's, gets one section appended.
    """
    section = report_section(head, design_report)
    if _NO_REPORT.search(brief):
        return _NO_REPORT.sub(lambda _: section, brief, count=1)
    return f"{brief.rstrip(chr(10))}\n\n{section}"
