// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package siblingpin_test

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/siblingpin"
)

func TestCheckSiblingPins(t *testing.T) {
	t.Parallel()
	const mod = "go.tbhb.dev/tbhbdev/factory/config"
	const sha = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
	const cleanM = mod + " v0.1.10 " + sha + " clean\n"
	const dirtyM = mod + " v0.1.10 " + sha + " dirty\n"
	const okMod = "module go.tbhb.dev/tbhbdev/factory/cli\n\nrequire " + mod + " v0.1.10\n"
	const okSum = mod + " v0.1.10 h1:abc=\n" + mod + " v0.1.10/go.mod h1:def=\n"

	tests := []struct {
		name, manifest, goMod, goSum, wantErr string
		release                               bool
	}{
		{"no sibling requires", "", "module go.tbhb.dev/tbhbdev/factory/cli\n", "", "", false},
		{"current pin and sums", cleanM, okMod, okSum, "", false},
		{"stale pin", cleanM, "module m\nrequire " + mod + " v0.1.9\n", okSum, "does not match manifest v0.1.10", false},
		{"missing manifest tag", mod + " none - dirty\n", okMod, okSum, "has no ancestor tag", false},
		{"stale sum missing zip", cleanM, okMod, mod + " v0.1.10/go.mod h1:def=\n", "stale or missing go.sum", false},
		{"stale sum old version", cleanM, okMod, mod + " v0.1.9 h1:a=\n" + mod + " v0.1.9/go.mod h1:b=\n", "stale or missing go.sum", false},
		{"local replace rejected", cleanM, okMod + "\nreplace " + mod + " => ../config\n", okSum, "forbidden", false},
		{"untagged pseudo-version", cleanM, "module m\nrequire " + mod + " v0.1.11-0.20261207000000-abcdef123456\n", okSum, "untagged version", false},
		{"dirty allowed non-release", dirtyM, okMod, okSum, "", false},
		{"dirty fails in release", dirtyM, okMod, okSum, "untagged changes", true},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			dir := t.TempDir()
			paths := make([]string, 3)
			for i, item := range []struct{ name, body string }{{"m", tc.manifest}, {"go.mod", tc.goMod}, {"go.sum", tc.goSum}} {
				paths[i] = filepath.Join(dir, item.name)
				if err := os.WriteFile(paths[i], []byte(item.body), 0o600); err != nil {
					t.Fatal(err)
				}
			}
			err := siblingpin.Check(paths[0], paths[1], paths[2], tc.release)
			if tc.wantErr == "" && err != nil {
				t.Fatalf("unexpected error: %v", err)
			}
			if tc.wantErr != "" && (err == nil || !strings.Contains(err.Error(), tc.wantErr)) {
				t.Fatalf("expected %q, got %v", tc.wantErr, err)
			}
		})
	}
}
