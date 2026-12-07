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

	const (
		mod    = "go.tbhb.dev/tbhbdev/factory/config"
		sha    = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
		cleanM = mod + " v0.1.10 " + sha + " clean\n"
		dirtyM = mod + " v0.1.10 " + sha + " dirty\n"
		okMod  = "module go.tbhb.dev/tbhbdev/factory/cli\n\nrequire " + mod + " v0.1.10\n"
		okSum  = mod + " v0.1.10 h1:abc=\n" + mod + " v0.1.10/go.mod h1:def=\n"
		oldSum = mod + " v0.1.9 h1:a=\n" + mod + " v0.1.9/go.mod h1:b=\n"
		pseudo = "module m\nrequire " + mod + " v0.1.11-0.20261207000000-abcdef123456\n"
	)

	tests := []struct {
		name, manifest, goMod, goSum, wantErr string
		release                               bool
	}{
		{"no sibling requires", "", "module go.tbhb.dev/tbhbdev/factory/cli\n", "", "", false},
		{"current pin and sums", cleanM, okMod, okSum, "", false},
		{"stale pin", cleanM, "module m\nrequire " + mod + " v0.1.9\n", okSum, "does not match manifest", false},
		{"missing manifest tag", mod + " none - dirty\n", okMod, okSum, "has no ancestor tag", false},
		{"stale sum missing zip", cleanM, okMod, mod + " v0.1.10/go.mod h1:def=\n", "stale or missing go.sum", false},
		{"stale sum old version", cleanM, okMod, oldSum, "stale or missing go.sum", false},
		{"local replace rejected", cleanM, okMod + "\nreplace " + mod + " => ../config\n", okSum, "forbidden", false},
		{"untagged pseudo-version", cleanM, pseudo, okSum, "untagged version", false},
		{"dirty allowed non-release", dirtyM, okMod, okSum, "", false},
		{"dirty fails in release", dirtyM, okMod, okSum, "untagged changes", true},
	}

	for _, testCase := range tests {
		t.Run(testCase.name, func(t *testing.T) {
			t.Parallel()

			dir := t.TempDir()
			write := func(name, body string) string {
				path := filepath.Join(dir, name)

				err := os.WriteFile(path, []byte(body), 0o600)
				if err != nil {
					t.Fatal(err)
				}

				return path
			}

			mPath := write("m", testCase.manifest)
			modPath, sumPath := write("go.mod", testCase.goMod), write("go.sum", testCase.goSum)

			err := siblingpin.Check(mPath, modPath, sumPath, testCase.release)
			if err != nil && (testCase.wantErr == "" || !strings.Contains(err.Error(), testCase.wantErr)) {
				t.Fatalf("got err=%v, want %q", err, testCase.wantErr)
			} else if err == nil && testCase.wantErr != "" {
				t.Fatalf("expected %q, got nil", testCase.wantErr)
			}
		})
	}
}
