# Release record store and verification

`factory/release` persists immutable release cut intents as versioned JSON records using `factory/support/files` and the Go standard library. Each record also holds logical stage attempts (signing, tag, notes, verification, publish) with effect key, ordinal, cause, outcome, and time, plus release time, claimed receipts, withdrawals, external defect decisions, and repair links. An identical replay keeps its ordinal. A rerun with a new cause or outcome takes the next one.

It also checks published release kinds independently against destination state. It inventories destination writes to reconcile receipts in both directions. Matched items trigger fresh checks of version, tag, attestation subject digest, and trusted signer. Module checks compare the module tag against the proxy version, while app store checks separate submission from availability and keep dated mismatches.
