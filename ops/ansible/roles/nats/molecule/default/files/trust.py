"""Write an operator, a system account, an app account with JetStream and a user, as JSON, to argv[1]."""

import base64
import json
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

OPERATOR, ACCOUNT, USER, SEED = 14 << 3, 0, 20 << 3, 18 << 3


def b32(raw: bytes) -> str:
    crc = 0
    for byte in raw:
        crc ^= byte << 8
        for _ in range(8):
            crc = (
                ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
            )
    return base64.b32encode(raw + crc.to_bytes(2, "little")).decode().rstrip("=")


def raw(key: Ed25519PrivateKey, kind: serialization.PublicFormat) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.Raw, kind)


def public(prefix: int, key: Ed25519PrivateKey) -> str:
    return b32(bytes([prefix]) + raw(key, serialization.PublicFormat.Raw))


def seed(key: Ed25519PrivateKey) -> str:
    private = key.private_bytes(
        serialization.Encoding.Raw,
        serialization.PrivateFormat.Raw,
        serialization.NoEncryption(),
    )
    return b32(bytes([SEED | (USER >> 5), (USER & 31) << 3]) + private)


def jwt(signer: Ed25519PrivateKey, prefix: int, claims: dict) -> str:
    def part(value: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")

    head = part({"typ": "JWT", "alg": "ed25519-nkey"})
    body = part({"jti": "molecule", "iat": 1, "iss": public(prefix, signer), **claims})
    signature = base64.urlsafe_b64encode(signer.sign(f"{head}.{body}".encode()))
    return f"{head}.{body}.{signature.decode().rstrip('=')}"


operator, system, app, user = (Ed25519PrivateKey.generate() for _ in range(4))
system_id, app_id, user_id = (
    public(ACCOUNT, system),
    public(ACCOUNT, app),
    public(USER, user),
)
unlimited = {"subs": -1, "data": -1, "payload": -1, "conn": -1, "wildcards": True}
jetstream = {"mem_storage": -1, "disk_storage": -1, "streams": -1, "consumer": -1}
creds = (
    f"-----BEGIN NATS USER JWT-----\n"
    f"{jwt(app, ACCOUNT, {'name': 'app', 'sub': user_id, 'nats': {'type': 'user', 'version': 2}})}\n"
    f"------END NATS USER JWT------\n\n"
    f"-----BEGIN USER NKEY SEED-----\n{seed(user)}\n------END USER NKEY SEED------\n"
)
trust = {
    "operator_jwt": jwt(
        operator,
        OPERATOR,
        {
            "name": "molecule",
            "sub": public(OPERATOR, operator),
            "nats": {"type": "operator", "version": 2, "system_account": system_id},
        },
    ),
    "system_account": system_id,
    "accounts": {
        system_id: jwt(
            operator,
            OPERATOR,
            {
                "name": "SYS",
                "sub": system_id,
                "nats": {"type": "account", "version": 2},
            },
        ),
        app_id: jwt(
            operator,
            OPERATOR,
            {
                "name": "APP",
                "sub": app_id,
                "nats": {
                    "type": "account",
                    "version": 2,
                    "limits": unlimited | jetstream,
                },
            },
        ),
    },
    "creds": creds,
}
Path(sys.argv[1]).write_text(json.dumps(trust))
