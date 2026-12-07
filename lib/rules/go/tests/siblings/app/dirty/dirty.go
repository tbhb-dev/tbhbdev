// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package dirty holds planted findings for the app sibling-module fixture.
package dirty

import (
	"os"

	"example.com/siblings/lib/dirty"
)

// Dirty has an errcheck finding under app's config and a misspelling that
// only lib's config enables.
// Teh comment has a misspelling: recieve.
func Dirty() {
	dirty.Dirty()
	os.Remove("missing")
}
