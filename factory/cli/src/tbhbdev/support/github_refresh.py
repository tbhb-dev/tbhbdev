"""Request fresh GitHub credentials from the local token server."""

import os
import socket
from contextlib import suppress
from pathlib import Path

SOCKET_NAME = "token.sock"
OK = "ok\n"
TIMEOUT = 30.0
FRESH_REFUSAL = "could not get a fresh GitHub credential before push"


class RefreshError(Exception):
    """The token server could not refresh the credential."""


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
        raise RefreshError(reply.strip() or FRESH_REFUSAL)
