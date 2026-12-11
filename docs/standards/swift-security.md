---
type: Standard
id: swift-security
practice: software-development
title: Swift security standard
description: Keychain storage, transport security, secrets, and backend sign-in through ASWebAuthenticationSession for every Swift app.
status: active
owner: tools
updated: "2026-12-11"
---

# Swift security standard

<!-- cspell:words ASWeb xcconfig xcprivacy -->

## Purpose

Use this standard to store credentials on Apple devices in the Keychain and to keep secrets out of app bundles.
Network traffic uses Transport Layer Security (TLS) with the system's certificate checks.
It also sets how an app signs in through a Backend For Frontend (BFF) without holding the identity provider's tokens.
Stable rule IDs (`swift-security-NNN`) let reviews and checks cite the same obligation.

## Scope

This standard applies to every Swift app and library in a first-party tbhb-dev repository.
Rules `swift-security-007` through `swift-security-014` apply to an app that signs its user in through a backend, such as the factory apps with their Go backends.
The [security standard](security.md) sets the repository-wide rules, and this page adds what's specific to Apple platforms.
Code signing and notarization stay outside this page, under their own Decisions.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `swift-security-001` | `must` | Store each token, password, and private key in the Keychain, not in `UserDefaults`, a file, or a property list. | The Keychain encrypts items at rest and enforces their access rules. `UserDefaults` and plain files don't. [Keychain services](https://developer.apple.com/documentation/security/keychain-services) | Pull request review |
| `swift-security-002` | `must` | Give each Keychain item a `ThisDeviceOnly` accessibility class, `WhenUnlocked` by default and `AfterFirstUnlock` only for background access. | A `ThisDeviceOnly` item stays out of backups and device migration, and with `WhenUnlocked` no process can read it on a locked device. [WhenUnlockedThisDeviceOnly](https://developer.apple.com/documentation/security/ksecattraccessiblewhenunlockedthisdeviceonly) · [AfterFirstUnlockThisDeviceOnly](https://developer.apple.com/documentation/security/ksecattraccessibleafterfirstunlockthisdeviceonly) | Pull request review |
| `swift-security-003` | `must` | Keep secrets out of Swift sources, `Info.plist`, `.xcconfig` files, and bundle resources. | Anyone with the app can unpack its bundle and read every string in it. [Mobile app storage requirements](https://mas.owasp.org/MASVS/05-MASVS-STORAGE/) | `gitleaks` through the repository's secret scan, and Pull request review |
| `swift-security-004` | `must` | Leave App Transport Security (ATS) on, with no `NSAllowsArbitraryLoads` key in `Info.plist`. | ATS requires TLS 1.2 or later with forward secrecy and a trusted certificate. [Preventing insecure network connections](https://developer.apple.com/documentation/security/preventing-insecure-network-connections) · [`NSAppTransportSecurity`](https://developer.apple.com/documentation/bundleresources/information-property-list/nsapptransportsecurity) | Pull request review of `Info.plist` |
| `swift-security-005` | `must` | Give each ATS exception domain in `Info.plist` a comment beside it that states the reason. | An exception weakens transport security for one host, and a reviewer needs the case for it in the same place. [`NSAppTransportSecurity`](https://developer.apple.com/documentation/bundleresources/information-property-list/nsapptransportsecurity) | Pull request review of `Info.plist` |
| `swift-security-006` | `must` | Don't override server trust evaluation in a `URLSession` delegate, except to add certificate pinning on top of the system's checks. | A delegate that accepts any certificate turns off TLS server authentication for every request it handles. [Certificate, key, and trust services](https://developer.apple.com/documentation/security/certificate-key-and-trust-services) | Pull request review |
| `swift-security-007` | `must` | Open sign-in pages in `ASWebAuthenticationSession`, never in a `WKWebView` or other embedded view. | An embedded view lets the app read the user's credentials on the provider's page, and the OAuth guidance for native apps rules it out. [ASWebAuthenticationSession](https://developer.apple.com/documentation/authenticationservices/aswebauthenticationsession) · [OAuth for native apps](https://www.rfc-editor.org/rfc/rfc8252) | Pull request review |
| `swift-security-008` | `must` | Keep the identity provider's client secret and user tokens on the backend. | A client secret in an app is public, and a provider token on a device grants everything the user's account can do. [OAuth for native apps](https://www.rfc-editor.org/rfc/rfc8252) · [OAuth security practice](https://www.rfc-editor.org/rfc/rfc9700) | Pull request review |
| `swift-security-009` | `must` | Give the app only a session credential that its backend issued. | A backend session credential limits a stolen device to that one backend, which can revoke it. [OAuth security practice](https://www.rfc-editor.org/rfc/rfc9700) | Pull request review |
| `swift-security-010` | `must` | Bind each sign-in to the app instance with a Proof Key for Code Exchange (PKCE) verifier. | PKCE stops another app that intercepts the callback from redeeming its code. [Proof Key for Code Exchange](https://www.rfc-editor.org/rfc/rfc7636) | Pull request review and a backend test that rejects a missing or wrong verifier |
| `swift-security-011` | `must` | Reject a sign-in callback whose `state` value doesn't match the one the app sent. | `state` rejects a callback that the app didn't start. [OAuth for native apps](https://www.rfc-editor.org/rfc/rfc8252) | Pull request review and a unit test of the callback handler |
| `swift-security-012` | `must` | Use a callback scheme in reverse-DNS form under a domain that tbhb-dev controls, or an `https` callback with an associated domain. | Another app can claim a short custom scheme, and a reverse-DNS or verified `https` callback narrows who receives the code. [OAuth for native apps](https://www.rfc-editor.org/rfc/rfc8252) · [Callback](https://developer.apple.com/documentation/authenticationservices/aswebauthenticationsession/callback) | Pull request review |
| `swift-security-013` | `should` | Set `prefersEphemeralWebBrowserSession` to `true` for sign-in. | The session then doesn't share cookies with Safari. Signing out of the app then doesn't leave a provider session behind on the device. [prefersEphemeralWebBrowserSession](https://developer.apple.com/documentation/authenticationservices/aswebauthenticationsession/prefersephemeralwebbrowsersession) | Pull request review |
| `swift-security-014` | `must` | Delete the session credential from the Keychain on sign-out and when the backend rejects it after a refresh. | A credential the backend no longer honors serves only an attacker who copies it. [OAuth security practice](https://www.rfc-editor.org/rfc/rfc9700) | Pull request review and a unit test of the sign-out path |
| `swift-security-015` | `must` | Write files that hold user data with `FileProtectionType.complete` unless the app must read them while the user has the device locked. | With complete protection, the system encrypts the file shortly after the user locks the device and decrypts it when the user next signs in to the device. [Encrypting your app's files](https://developer.apple.com/documentation/uikit/encrypting-your-app-s-files) · [`FileProtectionType`](https://developer.apple.com/documentation/foundation/fileprotectiontype) | Pull request review |
| `swift-security-016` | `must` | Commit no signing certificate, private key, or provisioning profile. | With a signing key from the repository, anyone could sign code as tbhb-dev. [Mobile app storage requirements](https://mas.owasp.org/MASVS/05-MASVS-STORAGE/) | `gitleaks` through the repository's secret scan, and Pull request review |
| `swift-security-017` | `must` | Include a `PrivacyInfo.xcprivacy` privacy manifest that lists each required-reason API in any app that goes to App Store Connect. | App Store Connect rejects an upload whose required-reason APIs, such as `UserDefaults`, have no declared reason. [Privacy manifest files](https://developer.apple.com/documentation/bundleresources/privacy-manifest-files) | Pull request review |

### Retired IDs (never reused)

None.

## How it's checked

The repository's secret scan runs `gitleaks` on every pull request, and it catches committed keys and tokens in Swift, property list, and configuration files.
For sign-in, the backend's tests reject a code exchange with a missing or wrong verifier, and the app's unit tests cover the callback and sign-out paths.
Reviewers check `Info.plist`, entitlements, and Keychain calls against the remaining rules.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Security standard](security.md)
- [Swift standard](swift.md)
- [Swift observability standard](swift-observability.md)
- [Swift testing standard](swift-testing.md)
