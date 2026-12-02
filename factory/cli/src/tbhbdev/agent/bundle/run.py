"""The host entry point for a bundled agent run."""

import hashlib
import stat
import sys
from contextlib import suppress
from importlib import metadata

import tbhbdev
from tbhbdev import version
from tbhbdev.agent import cli_bundle, runfiles
from tbhbdev.agent.bundle import arguments
from tbhbdev.agent.decisions import runfiles_names
from tbhbdev.agent.model import NAME, Invalid
from tbhbdev.agent.run_host import bazel_cache, dispatcher, intake

_SCAN_LIMIT, _PRIVATE = 1024 * 1024, 0o600


def main(argv: list[str], prog: str) -> int:
    """Start the dispatcher with this build's record for `NAME.build`.

    The dispatcher does not accept `--cli-sha256` or `--scan-sha256`, so it gets
    ARGV without them, after the scan config in the run folder passes its check. It
    writes the build record under its run lock after duplicate-run checks.
    """
    digest, rest = arguments.split_option(argv, arguments.DIGEST_OPTION)
    scan, rest = arguments.split_option(rest, arguments.SCAN_OPTION)
    name = arguments.run_name(rest)
    if name is None:
        # The dispatcher reports the missing name.
        return dispatcher.main(rest, prog)
    if digest is None:
        print(f"{prog}: {arguments.DIGEST_OPTION} is required", file=sys.stderr)
        return 1
    if not cli_bundle.matches(cli_bundle.PACKAGE.parent, digest):
        message = f"{prog}: the CLI bundle does not match {arguments.DIGEST_OPTION}"
        print(message, file=sys.stderr)
        return 1
    if NAME.fullmatch(name) and not _scan_config_matches(name, scan):
        message = f"{prog}: the scan config does not match {arguments.SCAN_OPTION}"
        print(message, file=sys.stderr)
        return 1
    record = arguments.record(_commit(), tbhbdev.__file__, digest)
    result = dispatcher.main(rest, prog, build=record)
    if NAME.fullmatch(name):
        # A filesystem error during cleanup must preserve the dispatcher's result.
        with suppress(OSError):
            files = intake.files_for(name)
            if files.exit_code_path().is_file(follow_symlinks=False):
                cli = files.root / f"{name}{runfiles_names.CLI}"
                bazel_cache.remove_owned_dir(files.root.parent.parent, cli)
                (files.root / f"{name}{runfiles_names.SCAN_CONFIG}").unlink(
                    missing_ok=True
                )
    return result


def _scan_config_matches(name: str, sha256: str | None) -> bool:
    """Whether the run folder holds this run's scan config, private, with SHA256."""
    if sha256 is None:
        return False
    path = intake.files_for(name).root / f"{name}{runfiles_names.SCAN_CONFIG}"
    try:
        text = runfiles.read_owned(path, _SCAN_LIMIT, path.name)
        mode = stat.S_IMODE(path.stat(follow_symlinks=False).st_mode)
    except OSError, Invalid:
        return False
    return mode == _PRIVATE and hashlib.sha256(text.encode()).hexdigest() == sha256


def _commit() -> str:
    """The build this process imports, from its install record or its stamp."""
    try:
        text = metadata.distribution(version.NAME).read_text("direct_url.json")
    except metadata.PackageNotFoundError:
        text = None
    return version.identity(text, version.build_module())
