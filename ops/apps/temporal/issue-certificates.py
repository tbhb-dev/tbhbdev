# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Issue, verify, and store the first Temporal certificates for a deployment."""

import argparse
import json
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

PURPOSE_NAMES = {
    "sslserver": "TLS Web Server Authentication",
    "sslclient": "TLS Web Client Authentication",
}


def run(command: list[str], action: str, payload: str = "") -> str:
    """Keep command output and secret input out of the terminal, even on failure."""
    try:
        return subprocess.run(
            command, input=payload, capture_output=True, text=True, check=True
        ).stdout
    except OSError, subprocess.CalledProcessError:
        raise SystemExit(f"Could not {action}.") from None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ca-url", required=True)
    parser.add_argument("--root", required=True, help="Trusted CA root PEM file")
    parser.add_argument("--provisioner", required=True)
    parser.add_argument("--provisioner-password-file", required=True)
    parser.add_argument("--frontend", required=True, help="Frontend service DNS name")
    parser.add_argument("--ui-identity", required=True, help="UI client SPIFFE URI")
    parser.add_argument(
        "--proof-identity", help="Proof client SPIFFE URI (required outside dqt)"
    )
    parser.add_argument("--vault", default="Temporal", help="Vault for the items")
    parser.add_argument(
        "--environment", help="Environment name appended to each item title"
    )
    args = parser.parse_args()
    if args.frontend.rstrip(".").lower() == "temporal":
        parser.error("--frontend must differ from the Compose service name")
    identities = [args.ui_identity]
    if args.proof_identity is not None:
        identities.append(args.proof_identity)
    elif args.vault != "dqt":
        parser.error("--proof-identity is required outside the dqt vault")
    if len(set(identities)) != len(identities) or not all(
        re.fullmatch(r"spiffe://tbhb[.]dev/[^/?#]+/[^/?#]+", identity)
        for identity in identities
    ):
        parser.error(
            "client identities must be distinct SPIFFE URIs from the CA trust domain"
        )

    suffix = f" {args.environment}" if args.environment else ""
    leaves = [
        (
            f"Temporal server TLS{suffix}",
            ("DNS:temporal", f"DNS:{args.frontend}"),
            ("sslserver", "sslclient"),
        ),
        (
            f"Temporal UI client TLS{suffix}",
            (f"URI:{args.ui_identity}",),
            ("sslclient",),
        ),
    ]
    if args.proof_identity is not None:
        leaves.append(
            (
                f"Temporal proof client TLS{suffix}",
                (f"URI:{args.proof_identity}",),
                ("sslclient",),
            )
        )
    listed = run(
        ["tbhbdev", "secret", "list", args.vault], f"access the {args.vault} vault"
    )
    existing = {line.split("\t")[1] for line in listed.splitlines()}
    if existing.intersection(title for title, _, _ in leaves):
        raise SystemExit(
            f"Temporal certificate items already exist in the {args.vault} vault. "
            "Reconcile them before reissuing."
        )

    os.umask(0o077)
    with TemporaryDirectory(prefix="temporal-tls-") as scratch:
        pairs: dict[str, tuple[Path, Path]] = {}
        for title, sans, purposes in leaves:
            cert = Path(scratch, f"{title}.pem")
            key = cert.with_suffix(".key")
            names = [san.split(":", 1)[1] for san in sans]
            run(
                [
                    "step",
                    "ca",
                    "certificate",
                    names[0],
                    str(cert),
                    str(key),
                    "--ca-url",
                    args.ca_url,
                    "--root",
                    args.root,
                    "--provisioner",
                    args.provisioner,
                    "--provisioner-password-file",
                    args.provisioner_password_file,
                    "--no-password",
                    "--insecure",
                    *(flag for name in names for flag in ("--san", name)),
                ],
                f"issue {title}",
            )
            run(
                ["step", "certificate", "verify", str(cert), "--roots", args.root],
                f"verify {title}",
            )
            for purpose in purposes:
                run(
                    [
                        "openssl",
                        "verify",
                        "-trusted",
                        args.root,
                        "-untrusted",
                        str(cert),
                        "-purpose",
                        purpose,
                        str(cert),
                    ],
                    f"verify {title} for {purpose}",
                )
            for extension, expected in (
                ("subjectAltName", set(sans)),
                ("extendedKeyUsage", {PURPOSE_NAMES[purpose] for purpose in purposes}),
            ):
                output = run(
                    ["openssl", "x509", "-noout", "-ext", extension, "-in", str(cert)],
                    f"verify {title} {extension}",
                )
                values = output.partition("\n")[2].strip()
                if set(re.split(r",\s+", values)) != expected:
                    raise SystemExit(f"Could not verify {title} {extension}.")
            public_cert = run(
                ["openssl", "x509", "-noout", "-pubkey", "-in", str(cert)],
                f"read the public key from {title}",
            )
            public_key = run(
                ["openssl", "pkey", "-pubout", "-passin", "pass:", "-in", str(key)],
                f"derive the public key for {title}",
            )
            if public_cert != public_key:
                raise SystemExit(f"Could not verify {title} key match.")
            pairs[title] = (cert, key)

        for title, (cert, key) in pairs.items():
            run(
                ["tbhbdev", "secret", "create", args.vault, title],
                f"store {title} in the {args.vault} vault",
                json.dumps(
                    {"certificate": cert.read_text(), "private-key": key.read_text()}
                ),
            )
            print(f"Stored {title} in the {args.vault} vault.", flush=True)


if __name__ == "__main__":
    main()
