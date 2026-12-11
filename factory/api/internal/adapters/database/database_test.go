// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package database_test

import (
	"os"
	"path/filepath"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/api/internal/adapters/database"
)

func TestOpenFileRefusesMissingOrInvalidURL(t *testing.T) {
	t.Parallel()

	invalid := filepath.Join(t.TempDir(), "database_url")
	if err := os.WriteFile(invalid, []byte("postgres://localhost:port/db\n"), 0o600); err != nil {
		t.Fatal(err)
	}

	for name, path := range map[string]string{
		"missing file": filepath.Join(t.TempDir(), "absent"),
		"invalid URL":  invalid,
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			db, err := database.OpenFile(path)
			if err == nil {
				db.Close()
				t.Fatal("OpenFile succeeded, want an error")
			}
		})
	}
}
