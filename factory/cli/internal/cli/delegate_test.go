// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli_test

import (
	"os"
	"path/filepath"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cli"
)

func TestHelperPath(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	self := filepath.Join(dir, "tbhbdev-next_linux_amd64")
	plain := filepath.Join(dir, "tbhbdev-next-content")
	suffixed := filepath.Join(dir, "tbhbdev-next-content_linux_amd64")

	if got := cli.HelperPath(self, "tbhbdev-next-content"); got != plain {
		t.Fatalf("no helper on disk: got %s, want %s", got, plain)
	}

	if err := os.WriteFile(suffixed, nil, 0o600); err != nil {
		t.Fatal(err)
	}

	if got := cli.HelperPath(self, "tbhbdev-next-content"); got != suffixed {
		t.Fatalf("suffixed helper: got %s, want %s", got, suffixed)
	}

	if got := cli.HelperPath(filepath.Join(dir, "tbhbdev-next"), "tbhbdev-next-content"); got != plain {
		t.Fatalf("unsuffixed root: got %s, want %s", got, plain)
	}
}
