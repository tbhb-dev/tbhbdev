"""Transfer the CLI bundle and run inputs."""

import hashlib
import io
import sys
import tarfile
from typing import TYPE_CHECKING

from tbhbdev.agent import transport
from tbhbdev.agent.decisions import runfiles_names as files
from tbhbdev.agent.launch.decisions import bootstrap
from tbhbdev.agent.model import Invalid

if TYPE_CHECKING:
    from tbhbdev.agent.launch.decisions.metadata import Run
    from tbhbdev.agent.model import Host, Settings
    from tbhbdev.agent.transport import Inputs


def send(  # noqa: PLR0913, PLR0917 -- launch transfer signature
    settings: Settings,
    host: Host,
    run: Run,
    bundle: bytes,
    inputs: Inputs,
    timeout: float,
    scan_config: str,
) -> None:
    digest = run.cli_sha256
    if digest is None:
        message = f"{run.name}: cli_sha256 is required"
        raise Invalid(message)
    entries: list[tuple[str, bytes]] = [
        (f"{run.name}{files.REQUEST}", inputs.request.encode()),
        (f"{run.name}{files.PROMPT}", inputs.prompt.encode()),
    ]
    if inputs.schema is not None:
        entries.append((f"{run.name}{files.SCHEMA}", inputs.schema.encode()))
    if inputs.designs is not None:
        entries.append((f"{run.name}{files.DESIGNS}", inputs.designs.encode()))
    entries.append((f"{run.name}{files.SCAN_CONFIG}", scan_config.encode()))
    entries.append((f"{run.name}.cli.tar", bundle))
    payload = io.BytesIO()
    with tarfile.open(fileobj=payload, mode="w") as tar:
        for member, data in entries:
            header = tarfile.TarInfo(member)
            header.mode, header.size = 0o600, len(data)
            tar.addfile(header, io.BytesIO(data))
    python = f"{sys.version_info.major}.{sys.version_info.minor}"
    transport.shell(
        settings,
        host,
        bootstrap.receive(
            run.name,
            settings.sockets_dir,
            digest,
            python,
            scan_sha256=hashlib.sha256(scan_config.encode()).hexdigest(),
        ),
        transport.Stdin(inputs.owner, payload.getvalue()),
        timeout=timeout,
    )
