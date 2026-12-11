// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package jetstream

import (
	"fmt"
	"testing"

	"github.com/nats-io/jwt/v2"
	"github.com/nats-io/nkeys"
)

// operator is a generated operator, SYS and EVENTS accounts, and one EVENTS
// user, in the shape of the deployed servers: no connection without the
// user's JWT and a signature of the server's nonce.
type operator struct {
	jwt     string
	system  string
	preload string
	creds   Credentials
}

// check panics on an error, which fails the test.
func check(err error) {
	if err != nil {
		panic(err)
	}
}

// claims panics on the nil that a constructor returns for an invalid key.
func claims[T any](value *T) *T {
	if value == nil {
		panic("invalid claims")
	}

	return value
}

func newOperator(tb testing.TB) operator {
	tb.Helper()

	pair := func(create func() (nkeys.KeyPair, error)) (nkeys.KeyPair, string) {
		key, err := create()
		check(err)

		public, err := key.PublicKey()
		check(err)

		return key, public
	}
	encode := func(claim jwt.Claims, key nkeys.KeyPair) string {
		token, err := claim.Encode(key)
		check(err)

		return token
	}

	signer, signerKey := pair(nkeys.CreateOperator)
	_, sysKey := pair(nkeys.CreateAccount)
	events, eventsKey := pair(nkeys.CreateAccount)
	user, userKey := pair(nkeys.CreateUser)

	operatorClaims := claims(jwt.NewOperatorClaims(signerKey))
	operatorClaims.SystemAccount = sysKey
	eventsClaims := claims(jwt.NewAccountClaims(eventsKey))
	eventsClaims.Limits.DiskStorage = accountLimit
	eventsClaims.Limits.Streams, eventsClaims.Limits.Consumer = -1, -1

	seed, err := user.Seed()
	check(err)

	return operator{
		jwt:    encode(operatorClaims, signer),
		system: sysKey,
		preload: fmt.Sprintf("%q: %q, %q: %q", sysKey, encode(jwt.NewAccountClaims(sysKey), signer),
			eventsKey, encode(eventsClaims, signer)),
		creds: Credentials{
			JWT: Secret(encode(jwt.NewUserClaims(userKey), events)), Seed: Secret(seed),
		},
	}
}
