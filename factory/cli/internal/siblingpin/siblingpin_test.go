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
	)

	tests := []struct {
		name, manifest, goMod, goSum, wantErr string
		release                               bool
	}{
		{"no sibling requires", "", "module go.tbhb.dev/tbhbdev/factory/cli\n", "", "", false},
		{"current pin and sums", cleanM, okMod, okSum, "", false},
		{
			"stale pin",
			cleanM,
			"module m\nrequire " + mod + " v0.1.9\n",
			okSum,
			"does not match manifest",
			false,
		},
		{"missing manifest tag", mod + " none - dirty\n", okMod, okSum, "has no ancestor tag", false},
		{"stale sum missing zip", cleanM, okMod, mod + " v0.1.10/go.mod h1:def=\n", "stale or missing go.sum", false},
		{
			"stale sum old version",
			cleanM,
			okMod,
			mod + " v0.1.9 h1:a=\n" + mod + " v0.1.9/go.mod h1:b=\n",
			"stale or missing go.sum",
			false,
		},
		{"local replace rejected", cleanM, okMod + "\nreplace " + mod + " => ../config\n", okSum, "forbidden", false},
		{
			"untagged pseudo-version",
			cleanM,
			"module m\nrequire " + mod + " v0.1.11-0.20261207000000-abcdef123456\n",
			okSum,
			"untagged version",
			false,
		},
		{"dirty allowed non-release", dirtyM, okMod, okSum, "", false},
		{"dirty fails in release", dirtyM, okMod, okSum, "untagged changes", true},
	}

	for _, testCase := range tests {
		t.Run(testCase.name, func(t *testing.T) {
			t.Parallel()

			manifestPath, goModPath, goSumPath := writeTestFiles(
				t,
				testCase.manifest,
				testCase.goMod,
				testCase.goSum,
			)

			err := siblingpin.Check(manifestPath, goModPath, goSumPath, testCase.release)
			if testCase.wantErr == "" && err != nil {
				t.Fatalf("unexpected error: %v", err)
			}

			if testCase.wantErr != "" && (err == nil || !strings.Contains(err.Error(), testCase.wantErr)) {
				t.Fatalf("expected %q, got %v", testCase.wantErr, err)
			}
		})
	}
}

func writeTestFiles(t *testing.T, manifest, goMod, goSum string) (string, string, string) {
	t.Helper()

	dir := t.TempDir()
	files := []struct{ name, body string }{
		{"m", manifest},
		{"go.mod", goMod},
		{"go.sum", goSum},
	}
	paths := make([]string, len(files))

	for i, item := range files {
		paths[i] = filepath.Join(dir, item.name)

		err := os.WriteFile(paths[i], []byte(item.body), 0o600)
		if err != nil {
			t.Fatal(err)
		}
	}

	return paths[0], paths[1], paths[2]
}
