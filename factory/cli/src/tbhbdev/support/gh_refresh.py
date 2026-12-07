"""Request a fresh GitHub installation token from a running token server."""

import os
import socket
from contextlib import suppress
from pathlib import Path

from tbhbdev.support.model import Invalid

SOCKET_NAME = "token.sock"
OK = "ok\n"
TIMEOUT = 30.0
FRESH_REFUSAL = "could not get a fresh GitHub credential before push"


def refresh_if_served() -> None:
    """Ask the host token server to refresh hosts.yml when running inside a run."""
    gh_dir = os.environ.get("GH_CONFIG_DIR")
    if not gh_dir or not (sock := Path(gh_dir) / SOCKET_NAME).is_socket():
        return
    reply = ""
    with suppress(OSError), socket.socket(socket.AF_UNIX) as client:
        client.settimeout(TIMEOUT)
        client.connect(str(sock))
        reply = client.makefile().readline()
    if reply != OK:
        raise Invalid(reply.strip() or FRESH_REFUSAL)
