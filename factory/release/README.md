# Release verification

`factory/release` checks published release kinds independently against destination state. It inventories destination writes to reconcile receipts in both directions. Matched items trigger fresh checks of version, tag, attestation subject digest, and trusted signer. Module checks compare the module tag against the proxy version, while app store checks separate submission from availability and keep dated mismatches.

This module depends on the Go standard library.
