"""The coordinator's file contract with run-host, relative to the run directory."""

DIRECTORY = "tbhbdev/agent-runs"
# The access ACL installed by the Linux host telemetry role on a private run directory.
ALLOY_ACCESS_ACL = """user::rwx
user:alloy:r-x
group::---
mask::r-x
other::---"""
REQUEST = ".request.json"
PROMPT = ".prompt"
SCHEMA = ".schema.json"
DESIGNS = ".designs.json"
PGID = ".pgid"
LAUNCHED = ".launched"
PHASE = ".phase"
OUT = ".out"
FINAL = ".out.final"
PLAN_OUT = ".plan.out"
PLANS = ".plans"
REPORT = ".report"
LOG = ".log"
BUILD = ".build"
CLI = ".cli"
CLI_ARCHIVE = ".cli.tar"
SCAN_CONFIG = ".scan.toml"
BRANCH = ".branch"
PR = ".pr"
PUBLICATION = ".publication"
EXIT_PRODUCER = ".exit_producer"
TERMINAL = ".terminal.json"
PROVIDER_USAGE = ".provider-usage.json"
REVIEW = ".review"
REVIEW_SENT = ".review.sent"
AFAKT = ".afakt.json"
BASE = ".base"
FETCHED_BASES = ".fetched_bases"
HEAD = ".head"
EXIT_CODE = ".exit_code"
LEGACY_EXIT_CODE = ".rc"
KEEP = ".keep"
STOP = ".stop"
EXIT_CODE_PENDING = ".exit_code.pending"
RUN_LOCK = ".run.lock"
FALLBACK = ".exit_code.fallback"
LEGACY_FALLBACK = ".rc.fallback"
OWNER = ".owner"
AUDIT = ".audit.json"
COMMANDS = ".commands.jsonl"
# The files that say where a run's work is and who set its exit status.
# A publication result is at most 300 characters.
END_FIELD_BYTES = 512
END_FIELDS = ("branch", "pr", "publication", "exit_producer")
# The run files that are folders.
DIRECTORIES = (CLI, PLANS, REPORT)
SUFFIXES = (
    REQUEST,
    PROMPT,
    SCHEMA,
    DESIGNS,
    PGID,
    LAUNCHED,
    PHASE,
    OUT,
    FINAL,
    PLAN_OUT,
    PLANS,
    REPORT,
    LOG,
    BUILD,
    CLI_ARCHIVE,
    SCAN_CONFIG,
    CLI,
    BRANCH,
    PR,
    PUBLICATION,
    EXIT_PRODUCER,
    TERMINAL,
    PROVIDER_USAGE,
    REVIEW,
    REVIEW_SENT,
    AFAKT,
    BASE,
    FETCHED_BASES,
    HEAD,
    KEEP,
    STOP,
    EXIT_CODE_PENDING,
    ".rc.pending",
    FALLBACK,
    LEGACY_FALLBACK,
    EXIT_CODE,
    LEGACY_EXIT_CODE,
    AUDIT,
    COMMANDS,
    RUN_LOCK,
    OWNER,  # Keep ownership until every other file is archived.
)
