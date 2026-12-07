// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package badprint is a boundary fixture for an aliased fmt.Println call.
package badprint

import f "fmt"

// Speak writes to stdout via an aliased fmt import.
func Speak() {
	_, _ = f.Println("hi")
}
