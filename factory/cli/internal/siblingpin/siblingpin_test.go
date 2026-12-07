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

func writeFixture(t *testing.T, manifest, goMod, goSum string) (string, string, string) {
	t.Helper()
	dir := t.TempDir()
	mPath := filepath.Join(dir, "manifest")
	modPath := filepath.Join(dir, "go.mod")
	sumPath := filepath.Join(dir, "go.sum")
	if err := os.WriteFile(mPath, []byte(manifest), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(modPath, []byte(goMod), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(sumPath, []byte(goSum), 0o600); err != nil {
		t.Fatal(err)
	}
	return mPath, modPath, sumPath
}

func TestCheckSiblingPins(t *testing.T) {
	t.Parallel()

	const validManifest = "go.tbhb.dev/tbhbdev/factory/config v0.1.10 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa clean\n"
	const dirtyManifest = "go.tbhb.dev/tbhbdev/factory/config v0.1.10 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa dirty\n"
	const validMod = "module go.tbhb.dev/tbhbdev/factory/cli\n\nrequire go.tbhb.dev/tbhbdev/factory/config v0.1.10\n"
	const validSum = "go.tbhb.dev/tbhbdev/factory/config v0.1.10 h1:abc=\ngo.tbhb.dev/tbhbdev/factory/config v0.1.10/go.mod h1:def=\n"

	tests := []struct {
		name     string
		manifest string
		goMod    string
		goSum    string
		release  bool
		wantErr  string
	}{
		{
			name:     "no sibling requires",
			manifest: "",
			goMod:    "module go.tbhb.dev/tbhbdev/factory/cli\n",
			goSum:    "",
		},
		{
			name:     "current pin and sums",
			manifest: validManifest,
			goMod:    validMod,
			goSum:    validSum,
		},
		{
			name:     "stale pin",
			manifest: validManifest,
			goMod:    "module go.tbhb.dev/tbhbdev/factory/cli\n\nrequire go.tbhb.dev/tbhbdev/factory/config v0.1.9\n",
			goSum:    "go.tbhb.dev/tbhbdev/factory/config v0.1.9 h1:abc=\ngo.tbhb.dev/tbhbdev/factory/config v0.1.9/go.mod h1:def=\n",
			wantErr:  "does not match manifest v0.1.10",
		},
		{
			name:     "missing manifest tag",
			manifest: "go.tbhb.dev/tbhbdev/factory/config none - dirty\n",
			goMod:    validMod,
			goSum:    validSum,
			wantErr:  "has no ancestor tag",
		},
		{
			name:     "stale sum missing zip hash",
			manifest: validManifest,
			goMod:    validMod,
			goSum:    "go.tbhb.dev/tbhbdev/factory/config v0.1.10/go.mod h1:def=\n",
			wantErr:  "stale or missing go.sum",
		},
		{
			name:     "stale sum old version",
			manifest: validManifest,
			goMod:    validMod,
			goSum:    "go.tbhb.dev/tbhbdev/factory/config v0.1.9 h1:abc=\ngo.tbhb.dev/tbhbdev/factory/config v0.1.9/go.mod h1:def=\n",
			wantErr:  "stale or missing go.sum",
		},
		{
			name:     "local replace rejected",
			manifest: validManifest,
			goMod:    validMod + "\nreplace go.tbhb.dev/tbhbdev/factory/config => ../config\n",
			goSum:    validSum,
			wantErr:  "forbidden",
		},
		{
			name:     "untagged pseudo-version rejected",
			manifest: validManifest,
			goMod:    "module go.tbhb.dev/tbhbdev/factory/cli\n\nrequire go.tbhb.dev/tbhbdev/factory/config v0.1.11-0.20261207000000-abcdef123456\n",
			goSum:    validSum,
			wantErr:  "untagged version",
		},
		{
			name:     "dirty manifest allowed in non-release",
			manifest: dirtyManifest,
			goMod:    validMod,
			goSum:    validSum,
			release:  false,
		},
		{
			name:     "dirty manifest fails in release",
			manifest: dirtyManifest,
			goMod:    validMod,
			goSum:    validSum,
			release:  true,
			wantErr:  "untagged changes",
		},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			mPath, modPath, sumPath := writeFixture(t, tc.manifest, tc.goMod, tc.goSum)
			err := siblingpin.Check(mPath, modPath, sumPath, tc.release)
			if tc.wantErr == "" {
				if err != nil {
					t.Fatalf("unexpected error: %v", err)
				}
				return
			}
			if err == nil {
				t.Fatalf("expected error containing %q, got nil", tc.wantErr)
			}
			if !strings.Contains(err.Error(), tc.wantErr) {
				t.Fatalf("expected error containing %q, got %v", tc.wantErr, err)
			}
		})
	}
}
