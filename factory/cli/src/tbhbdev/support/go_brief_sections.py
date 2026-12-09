"""The Go brief text and the standards it cites, shared with the evaluation."""

STANDARDS = ("go.md", "go-boundaries.md", "go-testing.md", "go-performance.md")
CLI_STANDARDS = ("ux-cli-human.md", "ux-cli-agent.md", "configuration.md")

SECTIONS = {
    "build": (
        "Go build",
        (
            "Before editing, record the property, its kind (safety or liveness), "
            "assumptions and witness. State the caller contract. Keep parsing and "
            "dispatch in the command, policy and interfaces in the domain, and I/O "
            "in adapters. Use the existing runner and test helpers. Declare changed "
            "package edges. Exercise the real caller and record each Verification "
            "result and target."
        ),
    ),
    "review": (
        "Go review",
        (
            "Within the assigned tier and round, trace changed command, domain and "
            "adapter edges. Check settings origins, error and exit mapping, streams, "
            "the stated property and its witness. Compare the Gazelle and Bazel "
            "evidence for the listed targets with the PR's Verification, coverage and "
            "budgets. Cite the path, observed behavior and check for each finding."
        ),
    ),
    "ci_fix": (
        "Go CI fix",
        (
            "Reproduce the failing label with `bazelisk test <failing-label> "
            "--test_output=errors`. Fix the import edge, analyzer finding, stale "
            "input, property or budget that caused it. Compare budget measurements "
            "with the pinned baseline. Inspect the Gazelle diff, rerun the failing "
            "label and run the affected checks below. Record the before and after "
            "results."
        ),
    ),
}
