// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package mode_test

import (
	"testing"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/mode"
)

func TestSkeleton(t *testing.T) {
	t.Parallel()

	for _, test := range []struct {
		name       string
		deployment string
		build      string
		want       bool
	}{
		{name: "bare", deployment: "", build: "", want: true},
		{name: "versioned", deployment: "factory", build: "build-1", want: false},
		{name: "deployment only", deployment: "factory", build: "", want: false},
		{name: "build only", deployment: "", build: "build-1", want: false},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			if got := mode.Skeleton(test.deployment, test.build); got != test.want {
				t.Errorf("Skeleton(%q, %q) = %t, want %t", test.deployment, test.build, got, test.want)
			}
		})
	}
}
