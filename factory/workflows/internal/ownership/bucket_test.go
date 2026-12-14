// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package ownership_test

import (
	"testing"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/ownership"
)

func TestBucket(t *testing.T) {
	t.Parallel()

	for _, testCase := range []struct {
		repo   string
		number int
		want   int
	}{
		{"example/widgets", 42, 20},
		{"example/widgets", 43, 89},
		{"example/other", 42, 95},
	} {
		if got := ownership.Bucket(testCase.repo, testCase.number); got != testCase.want {
			t.Errorf("Bucket(%q, %d) = %d, want %d", testCase.repo, testCase.number, got, testCase.want)
		}
	}
}
