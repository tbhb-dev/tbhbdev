// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package configtest builds synthetic configuration snapshots for tests.
package configtest

import (
	"testing"

	"go.tbhb.dev/tbhbdev/factory/config"
)

// Snapshot builds a snapshot from schema defaults and the supplied layers in
// precedence order. It fails the test if any input is invalid.
func Snapshot(tb testing.TB, inputs ...config.Input) config.Config {
	tb.Helper()

	snapshot, err := config.New(inputs...)
	if err != nil {
		tb.Fatalf("build configuration snapshot: %v", err)
	}

	return snapshot
}
