"""Format the design-report section shared by review prompts and run-host."""


def format_section(report: str | None, head: str | int) -> str:
    """Return the design-report markdown section or its missing-report notice."""
    body = report.strip() if report is not None else ""
    if body:
        return f"### Design report\n{body}"
    return f"### Design report\nMissing: no matching design-report artifact for {head}."
