// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package x is a boundary fixture where an adapter imports the Factory.
package x

import "go.tbhb.dev/tbhbdev/factory/cli/go_checks/fixtures/arch/internal/cli"

// New returns a Factory.
func New() cli.Factory {
	return cli.Factory{}
}
