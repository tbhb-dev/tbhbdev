# Bazel reaches the remote cache from inside `srt`

<!-- cspell:words socat processwrapper ALPN -->

## Question

What route lets Bazel inside `srt` (sandbox-runtime) read from `bazel-cache.tbhb.dev`, on Linux and macOS, without opening egress?

## Answer

On Linux, a forwarder outside the sandbox works. It is one Unix socket relayed to the cache's port 443, and Bazel reads it through `--remote_proxy=unix:<socket>`. It needs `allowAllUnixSockets: true`. A build inside `srt` then gets the same 108 remote cache hits as a build outside it.

Two limits stand. The macOS run did not happen, because this run had no macOS host. The socket also reaches other sites on the cache's CDN edge, so it is not limited to one host.

## Setup

| Item | Value |
| --- | --- |
| Host | Linux 6.18 (WSL2), `bwrap` and `socat` 1.8.0.0 from the distribution |
| `srt` | 0.0.83, installed with npm, started with `srt --settings <file> -c <command>` |
| Bazel | 9.3.3 through Bazelisk, remote cache read only, as the agent hosts configure it |
| Target | `//tools/lint/servicecheck:servicecheck_lib`, 125 actions, after `bazelisk clean` and `bazelisk shutdown` |
| Counting | `--disk_cache=` so the disk cache can't hide remote hits. The count is the `INFO: N processes` line |
| Forwarder | `socat -d -d UNIX-LISTEN:<socket>,fork,mode=600 TCP:bazel-cache.tbhb.dev:443`, run outside `srt` |
| Policy | `allowedDomains: []` (egress closed), write roots for `/tmp`, the checkout and `~/.cache` |

Each sandboxed run started the Bazel server inside `srt`, because the server was shut down first.

## AC1: the gate with the forwarder, and cache hits

| Run | Where | Result |
| --- | --- | --- |
| Baseline | Outside `srt` | `125 processes: 108 remote cache hit, 17 internal`, 5.1 s |
| Control | Inside `srt`, no forwarder | `125 processes: 17 internal, 108 processwrapper-sandbox`, 41.5 s, 0 hits |
| Forwarder, default Unix-socket policy | Inside `srt` | Fails: `newSocketDomain(..) failed: Operation not permitted` |
| Forwarder, `allowAllUnixSockets: true` | Inside `srt` | `125 processes: 108 remote cache hit, 17 internal`, 10.7 s |
| Forwarder, `allowUnixSockets: [<socket>]` | Inside `srt` | Fails with the same `Operation not permitted` |

Raw output, trimmed to the lines that matter:

```text
# baseline, outside srt
INFO: Elapsed time: 5.050s, Critical Path: 2.32s
INFO: 125 processes: 108 remote cache hit, 17 internal.

# control, inside srt, no forwarder
WARNING: Remote Cache: bazel-cache.tbhb.dev: Temporary failure in name resolution
INFO: Elapsed time: 41.531s, Critical Path: 34.39s
INFO: 125 processes: 17 internal, 108 processwrapper-sandbox.

# forwarder, inside srt, allowAllUnixSockets: true
INFO: Elapsed time: 10.725s, Critical Path: 2.89s
INFO: 125 processes: 108 remote cache hit, 17 internal.

# forwarder, inside srt, default Unix-socket policy or allowUnixSockets list
Caused by: io.netty.channel.unix.Errors$NativeIoException: newSocketDomain(..) failed: Operation not permitted
```

The control reproduces the issue's symptom. `srt` prints no denial line. Bazel prints one warning, falls back to local execution, and the build still succeeds, only 8 times slower. A build that doesn't read the counts can look healthy.

On Linux the seccomp filter blocks creating any `AF_UNIX` socket, so an `allowUnixSockets` list doesn't help. `--remote_proxy` needs the socket to exist, so the route depends on `allowAllUnixSockets: true`, which is the setting decision S1 already proposes for the Linux agent VMs.

**macOS: not run.** This run had no macOS host. The macOS rows of AC1 stay open. The design says `allowUnixSockets` has no effect there, so the route should only need the forwarder and the flag. That is a prediction, not a result.

## AC2: encryption and the credential helper

Encryption holds end to end. The forwarder is a byte relay, so Bazel's TLS session ends at the cache's edge, and the forwarder never sees plaintext. A `curl --unix-socket` request from inside `srt`:

```text
http=401 ssl_verify=0
* SSL connection using TLSv1.3 / TLS_AES_256_GCM_SHA384 / X25519 / id-ecPublicKey
* ALPN: server accepted h2
*  subject: CN=tbhb.dev
*  issuer: C=US; O=Google Trust Services; CN=WE1
```

The credential helper works inside the sandbox when it can read its own folder:

- The helper is a shell script that reads a token file beside it and prints an `Authorization` header. It makes no network call.
- Without a header the cache answers 401. With the helper's header the same request answers 404, a clean miss on an all-zero hash, so the header is accepted.
- Run inside `srt`, the helper printed `{"headers":{"Authorization":["Bearer <redacted>"]}}`.
- With `denyRead` on the helper's folder, Bazel fails hard: `CredentialHelperException: ... Cannot run program ".../credential-helper": Exec failed, error: 2`, and `Build did NOT complete successfully`. The run policy must leave that folder readable, which also means the sandboxed run can read the cache token.

## AC3: the socket connects to no other host

Partly. The forwarder dials only the addresses the cache name resolves to. Its log for the Bazel run shows 13 outbound connections, all to port 443 on three addresses:

```text
2 opening connection to AF=2 104.26.4.153:443
9 opening connection to AF=2 104.26.5.153:443
2 opening connection to AF=2 172.67.69.22:443
```

`ss -tnp` during the build showed the same three remote addresses for the `socat` children and nothing else.

That limit is on addresses, not hosts. Those addresses are a CDN edge, and it picks the site from the TLS name. Through the socket from inside `srt`:

```text
example.com:        http=200 ssl_verify=0
www.cloudflare.com: http=200 ssl_verify=0
```

So a process in the sandbox can read any site on the same edge by choosing its name, with a valid certificate. The route doesn't open general egress, but it isn't a single-host route either. Without the socket, direct connections fail (`Could not resolve host`), so the socket is the only path.

## Findings

1. **Linux route works** with the forwarder, `--remote_proxy=unix:<socket>` and `allowAllUnixSockets: true`. Cache hits match the unsandboxed build.
2. **`allowUnixSockets` can't replace `allowAllUnixSockets` on Linux** in 0.0.83 here. Narrowing the socket is not available, so a run can connect to any Unix socket it can see (debt S1 already records).
3. **The route is not host-limited.** Any Cloudflare-fronted site is reachable through the socket. A forwarder that speaks `CONNECT`-free TLS can't fix that by itself. A forwarder that checks the SNI name, or a cache address that doesn't share its edge with other sites, would close it.
4. **A broken route is quiet.** Without the forwarder Bazel only warns, then rebuilds locally. A sandboxed run should check the `remote cache hit` count, not the exit code.
5. **The helper folder must stay readable** in the sandbox, or every cache read fails.
6. **Decision S5 under open egress.** With egress open the forwarder is unnecessary on the design's current text. This spike covers the closed-egress case, which is what a future egress limit would need. The direct route under open egress was not run here.

## Not done

- macOS run of the gate (AC1).
- A forwarder that checks the SNI name.
- The direct route under open egress, which needs the library launcher, not the `srt` command line.
