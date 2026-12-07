// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package clean imports a dirty sibling package while remaining clean itself.
package clean

import "example.com/siblings/lib/dirty"

// Call calls the sibling package.
func Call() {
	dirty.Dirty()
}
