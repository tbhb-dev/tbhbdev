---
type: Architecture Overview
title: Context and scope
description: The agents, operators, and GitHub around tbhbdev-next, and one authenticated request to the GitHub API traced through the repository reader.
tags: [architecture, go, github]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-08T00:00:00Z"
---

# Context and scope

## Neighbors

`tbhbdev-next` talks to three neighbors. It has no other external interfaces.

| Neighbor | Direction | What passes |
| --- | --- | --- |
| Operators | In and out | Arguments and standard input from a terminal. Output and exit status back. |
| Agents | In and out | The same arguments and streams, through harness hooks, and through scripts. Agents read the output. |
| GitHub | Out and back | HTTPS requests to the GitHub REST API at one fixed origin, and the JSON responses. |

```mermaid
flowchart LR
    O["Operators"] -- "arguments, stdin" --> T["tbhbdev-next"]
    A["Agents"] -- "arguments, stdin" --> T
    T -- "output, exit status" --> O
    T -- "output, exit status" --> A
    T -- "HTTPS requests with a token" --> G["GitHub REST API"]
    G -- "JSON responses" --> T
    T -- "gh auth token" --> GH["Real gh executable"]
```

The token comes from the real `gh` executable, which the tool runs as a child process. The tool never reads a token from its own configuration.

## One authenticated request

One request reads one repository. The adapter in `factory/cli/internal/adapters/githubrepo` fills the `repo.Reader` interface from `factory/cli/internal/domain/repo`. Below is a trace of the success case in `TestRepositoryProjectsResponse` in `githubrepo_test.go`.

1. The caller passes `owner/name` to `repo.View`. `ParseName` splits it and rejects any name GitHub wouldn't accept. `View` then calls `Repository` on the reader.
2. `Client.Repository` calls `Repositories.Get` of `go-github`. `New` built the client with an `https` origin and a certificate pool, and verifies certificates against that pool alone.
3. The transport `policy` runs next. It checks that the context hasn't ended, then calls the injected `reserve` function once, and then the injected `token` function. If either fails, the request stops there.
4. `policy` clones the request and sets the `Authorization` header to the token with the `Bearer` scheme, then sends it. The request is `GET /repos/o/n` at the origin. A redirect ends the request with `ErrUnexpected`.
5. GitHub answers with a status and a JSON body. A `200` response with a repository body becomes a `repo.Info` with the full name, the default branch, and the private flag. Other statuses map to `ErrUnauthorized`, `ErrForbidden`, `ErrNotFound`, or `ErrUnexpected`, and an unreadable body maps to `ErrMalformed`.

```mermaid
sequenceDiagram
    participant C as Caller
    participant R as repo.View
    participant G as githubrepo.Client
    participant P as policy
    participant H as GitHub API
    C->>R: View(ctx, reader, "o/n")
    R->>G: Repository(ctx, "o", "n")
    G->>P: GET /repos/o/n
    P->>P: reserve once, fetch token
    P->>H: GET /repos/o/n with Authorization header
    H-->>P: 200 with full_name, default_branch, private
    P-->>G: response
    G-->>R: repo.Info
    R-->>C: repo.Info
```

`TestRepositoryProjectsResponse` confirms the same request. Its server records the first request, and the test compares it with `GET /repos/o/n` and the `Authorization` header that carries the test token. Failure tests check that each response follows one reservation and one request. A refusal test checks that a failed reservation, a failed token lookup, an expired deadline, and an untrusted certificate each fail before the adapter sends a request without a reservation.

## Scope

In scope: reading a repository through `repo.View` and the `githubrepo` adapter. No command calls `repo.View` yet. A future caller wires `reserve` and `token`. The `credential` adapter reads a token by running `gh auth token --hostname github.com`, and its `Token` function is the intended source for the `token` function.

Out of scope: writes to GitHub, redirects, and any origin other than the one given to `New`.
