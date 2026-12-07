// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package label names a number through the sibling module.
package label

import "example.com/siblings/lib"

// Of names n.
func Of(n int) string {
	if n > 0 {
		return lib.Positive()
	}
	return lib.NonPositive()
}
