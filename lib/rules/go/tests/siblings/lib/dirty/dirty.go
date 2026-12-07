// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package dirty holds planted findings for the sibling-module lint fixture.
package dirty

import "os"

// Dirty has a misspell finding under lib's config and an unchecked error
// that only app's config enables.
// Teh comment has a misspelling: recieve.
func Dirty() {
	os.Remove("missing")
}
