"""Hostile receive-stream fixtures for the wire format."""

import tarfile

from tbhbops.deploy import protocol as wire

REQUEST = wire.Request("o11y", "a" * 40, "123")


def chained_pax() -> bytes:
    header = tarfile.TarInfo("pax")
    header.type = tarfile.XHDTYPE
    return header.tobuf() * 400 + wire.pack(REQUEST, {"release/config": b"x"}, {})
