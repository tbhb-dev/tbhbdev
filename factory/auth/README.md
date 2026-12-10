# Auth library

The module seals browser sessions into a host-only cookie.
Run the tests with `bazelisk test --config=ci //factory/auth/...`.

`session.Seal` encrypts and authenticates a session under the first key of a secret file of `id:hex` lines. `session.Open` opens it under any key listed. To rotate a key, add a new first line.
`session.Cookie` builds the `__Host-session` cookie with `Secure`, `HttpOnly`, `SameSite=Lax` and no Domain. `session.ParseSetCookie` refuses any cookie with a Domain attribute.

Licensed under the [Apache License 2.0](../../LICENSE).
