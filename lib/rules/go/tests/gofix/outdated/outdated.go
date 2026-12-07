// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package outdated holds Go code that `go fix` modernizes.
package outdated

// Echo returns v unchanged.
func Echo(v interface{}) interface{} {
	return v
}
