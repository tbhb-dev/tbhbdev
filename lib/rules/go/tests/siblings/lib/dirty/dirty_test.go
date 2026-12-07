// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package dirty

import (
	"os"
	"testing"
)

// TestDirty has a misspell finding under lib's config and an unchecked error.
// Teh test comment has a misspelling: recieve.
func TestDirty(t *testing.T) {
	os.Remove("missing")
	Dirty()
}
