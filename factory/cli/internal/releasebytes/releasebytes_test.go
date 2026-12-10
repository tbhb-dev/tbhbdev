// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package releasebytes_test

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/budget"
)

const sizeMargin = 5

// The measured size of each release asset on the shared Cobra root, in bytes.
var assetBaselines = map[string]int{
	"tbhbdev-next_linux_amd64":  3694752,
	"tbhbdev-next_linux_arm64":  3539104,
	"tbhbdev-next_darwin_amd64": 3796928,
	"tbhbdev-next_darwin_arm64": 3583090,
}

func TestReleaseBytes(t *testing.T) {
	t.Parallel()

	seen := 0

	for path := range strings.FieldsSeq(os.Getenv("RELEASE_ASSETS")) {
		name := filepath.Base(path)

		baseline, ok := assetBaselines[name]
		if !ok {
			continue
		}

		data, err := os.ReadFile(filepath.Join(os.Getenv("TEST_SRCDIR"), path))
		if err != nil {
			t.Fatal(err)
		}

		seen++

		if limit := budget.Ceiling(baseline, sizeMargin); len(data) > limit {
			t.Errorf("%s is %d bytes, over %d", name, len(data), limit)
		}
	}

	if seen != len(assetBaselines) {
		t.Errorf("measured %d assets, want %d", seen, len(assetBaselines))
	}

	planted := assetBaselines["tbhbdev-next_linux_amd64"] * (100 + 2*sizeMargin) / 100
	if planted <= budget.Ceiling(assetBaselines["tbhbdev-next_linux_amd64"], sizeMargin) {
		t.Error("a planted size growth did not exceed the ceiling")
	}
}
