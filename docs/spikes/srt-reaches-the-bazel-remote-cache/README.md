# Bazel reads the remote cache from inside `srt`

<!-- cspell:words socat processwrapper ALPN servicecheck -->

## Question

What route lets Bazel inside `srt` (sandbox-runtime) read from `bazel-cache.tbhb.dev`, on Linux and macOS, without opening egress?

## Answer

On Linux a forwarder outside the sandbox works. It relays one Unix socket to the cache's port 443, and Bazel uses it through `--remote_proxy=unix:<socket>`. The sandbox needs `allowAllUnixSockets: true`. A build inside `srt` then gets the same 108 remote cache hits as a build outside it.

The macOS run didn't happen, because this run had no macOS host. The socket also connects to other sites behind the cache's content delivery network, so it limits addresses and doesn't limit hosts.

## Setup

| Item | Value |
| --- | --- |
| Host | Linux 6.18 (WSL2), `bwrap` and `socat` 1.8.0.0 from the distribution |
| `srt` | 0.0.83 from npm, started with `srt --settings <file> -c <command>` |
| Bazel | 9.3.3 through `bazelisk`, remote cache read only, as the agent hosts configure it |
| Target | `//tools/lint/servicecheck:servicecheck_lib`, 125 actions, after `bazelisk clean` and `bazelisk shutdown` |
| Counting | `--disk_cache=` stops the disk cache from hiding remote hits. The count comes from the `INFO: N processes` line |
| Forwarder | `socat -d -d UNIX-LISTEN:<socket>,fork,mode=600 TCP:bazel-cache.tbhb.dev:443`, run outside `srt` |
| Policy | `allowedDomains: []` (egress closed), write roots for `/tmp`, the checkout and `~/.cache` |

Each sandboxed run started its own Bazel server inside `srt`, because the previous server was shut down.

## AC1: the gate with the forwarder, and cache hits

| Run | Where | Result |
| --- | --- | --- |
| Baseline | Outside `srt` | `125 processes: 108 remote cache hit, 17 internal`, 5.1 s |
| Control | Inside `srt`, without the forwarder | `125 processes: 17 internal, 108 processwrapper-sandbox`, 41.5 s, 0 hits |
| Forwarder, default Unix-socket policy | Inside `srt` | Fails with `newSocketDomain(..) failed: Operation not permitted` |
| Forwarder, `allowAllUnixSockets: true` | Inside `srt` | `125 processes: 108 remote cache hit, 17 internal`, 10.7 s |
| Forwarder, `allowUnixSockets: [<socket>]` | Inside `srt` | Fails with the same `Operation not permitted` |

Raw output, trimmed to the lines that matter:

```text
# baseline, outside srt
INFO: Elapsed time: 5.050s, Critical Path: 2.32s
INFO: 125 processes: 108 remote cache hit, 17 internal.

# control, inside srt, without the forwarder
WARNING: Remote Cache: bazel-cache.tbhb.dev: Temporary failure in name resolution
INFO: Elapsed time: 41.531s, Critical Path: 34.39s
INFO: 125 processes: 17 internal, 108 processwrapper-sandbox.

# forwarder, inside srt, allowAllUnixSockets: true
INFO: Elapsed time: 10.725s, Critical Path: 2.89s
INFO: 125 processes: 108 remote cache hit, 17 internal.

# forwarder, inside srt, default Unix-socket policy or allowUnixSockets list
Caused by: io.netty.channel.unix.Errors$NativeIoException: newSocketDomain(..) failed: Operation not permitted
```

The control reproduces the issue's symptom. `srt` prints nothing about a denial. Bazel prints one warning and runs every action locally. The build succeeds, 8 times slower. Only the hit count shows the failure.

On Linux the seccomp filter blocks creation of any `AF_UNIX` socket, so an `allowUnixSockets` list doesn't help. `--remote_proxy` needs that socket. The route depends on `allowAllUnixSockets: true`, the value decision S1 already proposes for the Linux agent VMs.

**macOS: not run.** The macOS rows of AC1 remain open. The design says `allowUnixSockets` has no effect on macOS, which predicts that the forwarder and the flag suffice. A run on macOS has to confirm that prediction.

## AC2: encryption and the credential helper

Encryption holds from Bazel to the cache. The forwarder relays bytes, so Transport Layer Security ends at the cache's edge and the forwarder never handles plaintext. A `curl --unix-socket` request from inside `srt`:

```text
http=401 ssl_verify=0
* SSL connection using TLSv1.3 / TLS_AES_256_GCM_SHA384 / X25519 / id-ecPublicKey
* ALPN: server accepted h2
*  subject: CN=tbhb.dev
*  issuer: C=US; O=Google Trust Services; CN=WE1
```

The credential helper works inside the sandbox when it can read its own folder:

- The helper is a shell script. It reads a token file beside it and prints an `Authorization` header without any network call.
- The cache answers 401 to a request without the header. With the helper's header the same request gets 404, a clean miss on an all-zero hash. The cache accepts the header.
- Run inside `srt`, the helper printed `{"headers":{"Authorization":["Bearer <redacted>"]}}`.
- With `denyRead` on the helper's folder, Bazel fails hard: `CredentialHelperException: ... Cannot run program ".../credential-helper": Exec failed, error: 2`, then `Build did NOT complete successfully`. The run policy has to leave that folder readable, and a sandboxed run can then read the cache token.

## AC3: the socket connects to no other host

Partly. The forwarder dials the addresses the cache name resolves to. Its log for the Bazel run shows 13 outbound connections, all to port 443 on three addresses:

```text
2 opening connection to AF=2 104.26.4.153:443
9 opening connection to AF=2 104.26.5.153:443
2 opening connection to AF=2 172.67.69.22:443
```

`ss -tnp` during the build listed the same three remote addresses for the `socat` children and none other.

Those addresses belong to a content delivery network, and its edge picks the site from the Transport Layer Security server name. Through the socket from inside `srt`:

```text
example.com:        http=200 ssl_verify=0
www.cloudflare.com: http=200 ssl_verify=0
```

A process in the sandbox can read any site on the same edge by choosing its name, and gets a valid certificate. The route doesn't open general egress, and it doesn't pin one host either. Without the socket, direct connections fail with `Could not resolve host`, so the socket is the one path out.

## Findings

1. The Linux route works with the forwarder, `--remote_proxy=unix:<socket>` and `allowAllUnixSockets: true`. Cache hits match a build outside the sandbox.
2. On Linux, `allowUnixSockets` can't replace `allowAllUnixSockets` in 0.0.83. A run can connect to any Unix socket it can see, which debt S1 already records.
3. A process can connect through the socket to any site on the cache's edge. Checking the server name in the forwarder, or giving the cache an address shared with no other site, would limit it to one host.
4. A broken route is quiet. Without the forwarder Bazel warns once and rebuilds locally. Check the `remote cache hit` count in a sandboxed run, and don't rely on the exit code.
5. The policy has to leave the helper's folder readable, or every cache read fails.
6. Under open egress, the design's current text for S5 drops the forwarder. This spike covers the closed-egress case that a future egress limit would need. The direct route under open egress needs the library launcher, and this run didn't use it.

## Left open

- The macOS run of the gate (AC1).
- A forwarder that checks the server name.
- The direct route under open egress.
