// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package goodfmt is a boundary fixture for a permitted pure formatter.
package goodfmt

import "fmt"

// Label formats a string without writing to stdout.
func Label(name string) string {
	return fmt.Sprintf("item:%s", name)
}
