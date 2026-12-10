// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package jetstream

import (
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base32"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"testing"
	"time"
)

// The NKey type prefixes of the NATS identity keys.
const (
	prefixSeed     = 18 << 3
	prefixOperator = 14 << 3
	prefixAccount  = 0 << 3
	prefixUser     = 20 << 3
)

// operator is a generated operator, SYS and EVENTS accounts, and one EVENTS
// user, in the shape of the deployed servers: no connection without the
// user's JWT and a signature of the server's nonce. The tokens are built with
// the standard library so that the tests need no further module.
type operator struct {
	jwt      string
	system   string
	accounts map[string]string
	creds    Credentials
}

// identity is one NKey: its public key text and its signing key.
type identity struct {
	public  string
	private ed25519.PrivateKey
	seed    string
}

// crc16 is the CRC-16/XMODEM checksum that NKey text carries.
func crc16(data []byte) uint16 {
	var crc uint16

	for _, b := range data {
		crc ^= uint16(b) << 8

		for range 8 {
			if crc&0x8000 != 0 {
				crc = crc<<1 ^ 0x1021
			} else {
				crc <<= 1
			}
		}
	}

	return crc
}

func nkeyText(data []byte) string {
	sum := binary.LittleEndian.AppendUint16(data, crc16(data))

	return base32.StdEncoding.WithPadding(base32.NoPadding).EncodeToString(sum)
}

func newIdentity(tb testing.TB, prefix byte) identity {
	tb.Helper()

	public, private, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		tb.Fatal(err)
	}

	seed := append([]byte{prefixSeed | prefix>>5, (prefix & 31) << 3}, private.Seed()...)

	return identity{public: nkeyText(append([]byte{prefix}, public...)), private: private, seed: nkeyText(seed)}
}

type claims map[string]any

// token signs the claims as a NATS JWT with the issuer's key.
func token(tb testing.TB, issuer, subject identity, name string, nats claims) string {
	tb.Helper()

	body := claims{
		"iat": time.Now().Unix(), "iss": issuer.public, "name": name, "sub": subject.public, "nats": nats,
	}

	raw, err := json.Marshal(body)
	if err != nil {
		tb.Fatal(err)
	}

	digest := sha256.Sum256(raw)
	body["jti"] = base32.StdEncoding.WithPadding(base32.NoPadding).EncodeToString(digest[:])

	raw, err = json.Marshal(body)
	if err != nil {
		tb.Fatal(err)
	}

	encode := base64.RawURLEncoding.EncodeToString
	signing := encode([]byte(`{"typ":"JWT","alg":"ed25519-nkey"}`)) + "." + encode(raw)

	return signing + "." + encode(ed25519.Sign(issuer.private, []byte(signing)))
}

func newOperator(tb testing.TB) operator {
	tb.Helper()

	signer := newIdentity(tb, prefixOperator)
	sys, events, user := newIdentity(tb, prefixAccount), newIdentity(tb, prefixAccount), newIdentity(tb, prefixUser)

	limits := func(disk int64) claims {
		return claims{
			"subs": -1, "data": -1, "payload": -1, "imports": -1, "exports": -1, "wildcards": true,
			"conn": -1, "leaf": -1, "mem_storage": 0, "disk_storage": disk, "streams": -1, "consumer": -1,
		}
	}
	account := func(disk int64) claims {
		return claims{"limits": limits(disk), "type": "account", "version": 2}
	}

	return operator{
		jwt:    token(tb, signer, signer, "NATS", claims{"system_account": sys.public, "type": "operator", "version": 2}),
		system: sys.public,
		accounts: map[string]string{
			sys.public:    token(tb, signer, sys, "SYS", account(0)),
			events.public: token(tb, signer, events, "EVENTS", account(accountLimit)),
		},
		creds: Credentials{
			JWT: Secret(token(tb, events, user, "events", claims{
				"subs": -1, "data": -1, "payload": -1, "type": "user", "version": 2,
			})),
			Seed: Secret(user.seed),
		},
	}
}
