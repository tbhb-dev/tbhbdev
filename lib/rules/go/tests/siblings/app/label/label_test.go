// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package label

import "testing"

func TestOf(t *testing.T) {
	for n, want := range map[int]string{1: "positive", 0: "non-positive", -1: "non-positive"} {
		if got := Of(n); got != want {
			t.Errorf("Of(%d) = %q, want %q", n, got, want)
		}
	}
}
