"""Find and fill the design report in a rendered review brief."""

import re

_PULL_REQUEST = re.compile(r"^Judge the evidence for (\S+)#(\d+)\.", re.MULTILINE)
_NO_REPORT = re.compile(r"^No design report is available for \S+\.\n", re.MULTILINE)


def report_section(head: str, design_report: str | None) -> str:
    """The brief's design report lines for HEAD; None says no report exists."""
    if design_report is None:
        return f"No design report is available for {head}.\n"
    return f"Design report for {head}:\n{design_report}\n"


def pull_request_of(brief: str) -> int | None:
    """The pull request number a rendered review brief judges, if it names one."""
    found = _PULL_REQUEST.search(brief)
    return int(found[2]) if found else None


def attach_report(brief: str, head: str, design_report: str) -> str:
    """BRIEF with DESIGN_REPORT for HEAD where it said none was available."""
    section = report_section(head, design_report)
    return _NO_REPORT.sub(lambda _: section, brief, count=1)
