// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package b is a boundary fixture where a leaf imports a sibling leaf.
package b

import "go.tbhb.dev/tbhbdev/factory/cli/go_checks/fixtures/arch/internal/cmd/a"

// Call returns the sibling name.
func Call() string {
	return a.Name()
}
