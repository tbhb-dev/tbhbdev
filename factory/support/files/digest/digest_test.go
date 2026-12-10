// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package digest_test

import (
	"testing"

	"pgregory.net/rapid"

	"go.tbhb.dev/tbhbdev/factory/support/files/digest"
)

func TestDigestEqualForEqualBytesAndChangesWithOneByte(t *testing.T) {
	t.Parallel()

	rapid.Check(t, func(prop *rapid.T) {
		data := rapid.SliceOfN(rapid.Byte(), 1, -1).Draw(prop, "data")

		if got, again := digest.SHA256(data), digest.SHA256(append([]byte(nil), data...)); got != again {
			prop.Fatalf("equal bytes gave %s and %s", got, again)
		}

		edited := append([]byte(nil), data...)
		index := rapid.IntRange(0, len(data)-1).Draw(prop, "index")
		edited[index] ^= rapid.Byte().Filter(func(b byte) bool { return b != 0 }).Draw(prop, "flip")

		if digest.SHA256(data) == digest.SHA256(edited) {
			prop.Fatalf("editing byte %d did not change the digest", index)
		}
	})
}
