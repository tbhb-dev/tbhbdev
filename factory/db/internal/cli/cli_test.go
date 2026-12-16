// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli_test

import (
	"bytes"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/db/internal/cli"
)

const (
	databaseURLEnv        = "DATABASE_URL"
	appDatabaseURLFileEnv = "APP_DATABASE_URL_FILE"
	direct                = "postgres://factory_owner@postgres.example:5432/factory"
)

func writeAppURL(t *testing.T, content string) string {
	t.Helper()

	path := filepath.Join(t.TempDir(), "database_url")

	err := os.WriteFile(path, []byte(content), 0o600)
	if err != nil {
		t.Fatalf("write app URL file: %v", err)
	}

	return path
}

func run(t *testing.T, env map[string]string, args ...string) (int, string) {
	t.Helper()

	var stdout, stderr bytes.Buffer

	code := cli.Run(t.Context(), args, &stdout, &stderr, func(key string) string { return env[key] })

	return code, stdout.String() + stderr.String()
}

// TestDatabaseURLIsRequiredAndDirect expects migrate up and check to fail before they touch a database
// when DATABASE_URL is absent, names another user, or goes through PgBouncer.
func TestDatabaseURLIsRequiredAndDirect(t *testing.T) {
	t.Parallel()

	cases := map[string]struct{ url, want string }{
		"unset":        {"", "is not set"},
		"not postgres": {"http://factory_owner@host/db", "not a Postgres URL"},
		"other user":   {"postgres://factory_app@postgres.example:5432/factory", "factory_owner"},
		"pgbouncer":    {"postgres://factory_owner@pgbouncer.example:6432/factory", "not PgBouncer"},
		"tailnet":      {"postgres://factory_owner@postgres.example.ts.net:5432/factory", "not PgBouncer"},
	}

	for name, want := range cases {
		for _, args := range [][]string{{"migrate", "up"}, {"check"}} {
			t.Run(name+" "+strings.Join(args, " "), func(t *testing.T) {
				t.Parallel()

				code, out := run(t, map[string]string{databaseURLEnv: want.url}, args...)
				if code != 1 || !strings.Contains(out, want.want) {
					t.Fatalf("exit %d, output %q; want exit 1 naming %q", code, out, want.want)
				}
			})
		}
	}
}

// TestUnreachableDatabaseFailsTheCheck expects a direct owner URL that reaches no server to fail check.
func TestUnreachableDatabaseFailsTheCheck(t *testing.T) {
	t.Parallel()

	appFile := writeAppURL(t, "postgres://factory_app@127.0.0.1:1/factory?connect_timeout=1\n")

	code, out := run(
		t,
		map[string]string{
			databaseURLEnv:        "postgres://factory_owner@127.0.0.1:1/factory?connect_timeout=1",
			appDatabaseURLFileEnv: appFile,
		},
		"check",
	)
	if code != 1 || !strings.Contains(out, "check:") {
		t.Fatalf("exit %d, output %q; want exit 1 from check", code, out)
	}
}

// TestCheckRequiresAppDatabaseURLFile verifies APP_DATABASE_URL_FILE validation while allowing PgBouncer.
func TestCheckRequiresAppDatabaseURLFile(t *testing.T) {
	t.Parallel()

	cases := map[string]struct{ file, want string }{
		"unset":        {"", "is not set"},
		"missing":      {filepath.Join(t.TempDir(), "missing"), appDatabaseURLFileEnv},
		"not postgres": {writeAppURL(t, "http://factory_app@host/db\n"), "not a Postgres URL"},
		"other user":   {writeAppURL(t, direct+"\n"), "factory_app"},
		"pgbouncer":    {writeAppURL(t, "postgres://factory_app@127.0.0.1:6432/factory?connect_timeout=1\n"), "check:"},
	}

	for name, want := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			env := map[string]string{
				databaseURLEnv:        "postgres://factory_owner@127.0.0.1:1/factory?connect_timeout=1",
				appDatabaseURLFileEnv: want.file,
			}

			code, out := run(t, env, "check")
			if code != 1 || !strings.Contains(out, want.want) {
				t.Fatalf("exit %d, output %q; want exit 1 naming %q", code, out, want.want)
			}
		})
	}
}

// TestVersionAndUsage expects version to print and an unknown leaf to exit with the usage code.
func TestVersionAndUsage(t *testing.T) {
	t.Parallel()

	code, out := run(t, nil, "version")
	if code != 0 || strings.TrimSpace(out) != "dev" {
		t.Fatalf("version: exit %d, output %q; want exit 0 and dev", code, out)
	}

	code, _ = run(t, map[string]string{databaseURLEnv: direct}, "bogus")
	if code != 2 {
		t.Fatalf("unknown leaf: exit %d, want 2", code)
	}
}
