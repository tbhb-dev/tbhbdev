// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package dirty

import (
	"os"
	"testing"
)

// TestDirty has an errcheck finding under app's config and a misspelling.
// Teh test comment has a misspelling: recieve.
func TestDirty(t *testing.T) {
	os.Remove("missing")
	Dirty()
}
