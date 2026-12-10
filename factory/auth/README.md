# Auth library

The module seals browser sessions into a host-only cookie and signs short-lived service tokens.
Run the tests with `bazelisk test --config=ci //factory/auth/...`.

`session.Seal` encrypts a session with AES-GCM under the first key of a secret file of `id:hex` lines. `session.Open` opens it under any key listed, so a key rotates by adding a new first line.
`session.Cookie` builds the `__Host-session` cookie with `Secure`, `HttpOnly`, `SameSite=Lax` and no Domain. `session.ParseSetCookie` refuses a cookie that is not host-only.

Licensed under the [Apache License 2.0](../../LICENSE).
