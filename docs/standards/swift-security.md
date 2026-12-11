---
type: Standard
id: swift-security
practice: software-development
title: Swift security standard
description: Set how Swift apps sign users in and keep credentials and signing material.
status: active
owner: tools
updated: "2026-12-11"
---

# Swift security standard

## Purpose

Set how Swift apps sign users in and keep credentials and signing material. Stable rule IDs (`swift-security-NNN`) let reviews and checks cite the same obligation as wording evolves.

## Scope

This standard applies to any first-party Swift app that signs a user in through its backend. The [security standard](security.md) sets the general rules. Code signing is delegated to the agent accounts and this page sets only the rule against committed material.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `swift-security-007` | `must` | Open the backend's GitHub sign-in in `ASWebAuthenticationSession`. | The system sheet keeps the page apart from the app. | Pull request review |
| `swift-security-008` | `must` | Receive the callback on a reverse-DNS custom URL scheme. | Associated domains need Apple's network to reach the host, which tailnet-only names lack. | Pull request review |
| `swift-security-009` | `must` | Carry only a one-time code on the callback, never a token. | A URL can leak through the system. | Pull request review |
| `swift-security-010` | `must` | Generate a Proof Key for Code Exchange (PKCE) verifier for each sign-in attempt. | Another app can't redeem an intercepted code. | Pull request review |
| `swift-security-011` | `must` | Redeem the one-time code with the verifier that started the attempt. | The backend binds the code to the app instance. | Pull request review |
| `swift-security-012` | `must` | Keep the backend session credential in the Keychain. | The Keychain protects a secret that app storage doesn't. | Pull request review |
| `swift-security-013` | `must` | Keep GitHub tokens and the client secret on the server. | Anyone who installs the app can extract a secret that it contains. | Pull request review |
| `swift-security-014` | `must` | Don't sign in through an embedded web view. | The app could read the page's credentials. | Pull request review |
| `swift-security-016` | `must` | Commit no signing certificate, private key, or provisioning profile. | Anyone can read a key committed to a public repository. | Pull request review |

### Retired IDs (never reused)

None.

## How it's checked

Reviewers check each change against the rules and cite the rule ID in each finding. A rule with a planned gate uses pull request review until that gate merges.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Swift standard](swift.md)
- [Security standard](security.md)
