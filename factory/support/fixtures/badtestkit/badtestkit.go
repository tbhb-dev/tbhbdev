// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package badtestkit is a boundary fixture that imports testkit from a non-test file.
package badtestkit

import (
	"testing"

	"go.tbhb.dev/tbhbdev/factory/support/testkit"
)

// Isolate calls testkit.IsolatedHome from a non-test file to exercise depguard rejection.
func Isolate(t *testing.T) string {
	return testkit.IsolatedHome(t)
}
