// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package attrs

import (
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"testing"
)

var (
	keyLine    = regexp.MustCompile(`(?m)^  - key: (\S+)$`)
	memberLine = regexp.MustCompile(`(?m)^\s+- \{id: \S+, value: (\S+?),`)
)

// model returns the text of each attribute in the model file by key.
func model(t *testing.T) map[string]string {
	t.Helper()

	path := filepath.Join("..", "..", "..", "..", "lib", "semconv", "model", "tbhb", "attributes", "host_health.yaml")

	data, err := os.ReadFile(filepath.Clean(path))
	if err != nil {
		t.Fatalf("read model: %v", err)
	}

	text := string(data)
	keys := keyLine.FindAllStringSubmatchIndex(text, -1)
	out := map[string]string{}

	for i, loc := range keys {
		end := len(text)
		if i+1 < len(keys) {
			end = keys[i+1][0]
		}

		out[text[loc[2]:loc[3]]] = text[loc[1]:end]
	}

	return out
}

func TestConstantsMatchModel(t *testing.T) {
	t.Parallel()

	attributes := model(t)

	if _, ok := attributes[Target]; !ok {
		t.Errorf("model has no key %q", Target)
	}

	check, ok := attributes[Check]
	if !ok {
		t.Fatalf("model has no key %q", Check)
	}

	members := memberLine.FindAllStringSubmatch(check, -1)

	values := make([]string, 0, len(members))
	for _, m := range members {
		values = append(values, m[1])
	}

	slices.Sort(values)

	want := []string{CheckDisk, CheckMemory, CheckReachable}
	slices.Sort(want)

	if !slices.Equal(values, want) {
		t.Errorf("model check values = %v, constants = %v", values, want)
	}

	if len(attributes) != 2 {
		t.Errorf("model has %d keys, constants cover 2", len(attributes))
	}
}
