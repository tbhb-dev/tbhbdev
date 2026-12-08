// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package attrs

import (
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"testing"
)

var (
	keyPattern   = regexp.MustCompile(`key: (\S+)`)
	valuePattern = regexp.MustCompile(`value: (\w+)`)
)

// model returns the text of each attribute in the registry model by key.
func model(t *testing.T) map[string]string {
	t.Helper()

	path := filepath.Join(os.Getenv("TEST_SRCDIR"), os.Getenv("MODEL"))

	data, err := os.ReadFile(path) //nolint:gosec // The path is a Bazel runfile.
	if err != nil {
		t.Fatalf("read model: %v", err)
	}

	blocks := make(map[string]string)

	for _, block := range strings.Split(string(data), "  - key:")[1:] {
		match := keyPattern.FindStringSubmatch("key:" + block)
		blocks[match[1]] = block
	}

	return blocks
}

func TestConstantsMatchModel(t *testing.T) {
	t.Parallel()

	blocks := model(t)

	if len(blocks) != 2 {
		t.Errorf("model has %d attributes, want 2", len(blocks))
	}

	for _, key := range []string{Target, Check} {
		if _, ok := blocks[key]; !ok {
			t.Errorf("model has no key %q", key)
		}
	}

	values := make([]string, 0, 3)

	for _, match := range valuePattern.FindAllStringSubmatch(blocks[Check], -1) {
		values = append(values, match[1])
	}

	want := []string{CheckReachable, CheckDisk, CheckMemory}
	if !slices.Equal(values, want) {
		t.Errorf("model check values = %v, want %v", values, want)
	}
}
