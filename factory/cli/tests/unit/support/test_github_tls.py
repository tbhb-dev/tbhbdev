"""Tests for GitHub certificate roots."""

import ssl

from tbhbdev.support import github_tls


def test_public_roots_verifies_peers_and_loads_certificate_authorities() -> None:
    context = github_tls.public_roots()

    assert context.verify_mode is ssl.CERT_REQUIRED
    assert context.check_hostname is True
    assert context.cert_store_stats()["x509_ca"] > 0
