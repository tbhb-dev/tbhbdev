// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package jetstream

import _ "embed"

// The fixture is an operator, SYS and EVENTS accounts, and one EVENTS user, in
// the shape of the deployed servers: they accept no connection without the
// user's JWT and a signature of their nonce. The keys sign nothing but this
// test cluster. Fixed tokens keep the JWT and NKeys modules out of the direct
// dependencies.
var (
	//go:embed testdata/operator.conf
	operatorSettings string
	//go:embed testdata/user.jwt
	userJWT string
	//go:embed testdata/user.seed
	userSeed string
)

// newOperator returns the server settings of the fixture operator and the
// credentials of its EVENTS user.
func newOperator() (string, Credentials) {
	return operatorSettings, Credentials{JWT: Secret(userJWT), Seed: Secret(userSeed)}
}

// check panics on an error, which fails the test.
func check(err error) {
	if err != nil {
		panic(err)
	}
}
