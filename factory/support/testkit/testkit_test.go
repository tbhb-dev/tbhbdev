// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package testkit_test

import (
	"os"
	"path/filepath"
	"testing"

	"github.com/rogpeppe/go-internal/testscript"

	"go.tbhb.dev/tbhbdev/factory/support/testkit"
)

func TestIsolatedHome(t *testing.T) {
	t.Setenv("HOME", "/sentinel/home")

	home := testkit.IsolatedHome(t)
	if home == "/sentinel/home" || home == "" {
		t.Fatalf("IsolatedHome returned %q, want isolated temp directory", home)
	}

	envVars := map[string]string{
		"HOME":            home,
		"XDG_CACHE_HOME":  filepath.Join(home, ".cache"),
		"XDG_CONFIG_HOME": filepath.Join(home, ".config"),
		"XDG_DATA_HOME":   filepath.Join(home, ".local", "share"),
		"XDG_STATE_HOME":  filepath.Join(home, ".local", "state"),
	}

	for name, want := range envVars {
		if got := os.Getenv(name); got != want {
			t.Errorf("%s = %q, want %q", name, got, want)
		}

		info, err := os.Stat(want)
		if err != nil {
			t.Errorf("Stat(%q) for %s failed: %v", want, name, err)

			continue
		}

		if !info.IsDir() {
			t.Errorf("%q for %s is not a directory", want, name)
		}
	}
}

func TestNoTerminal(t *testing.T) {
	t.Setenv("TERM", "xterm-256color")
	t.Setenv("NO_COLOR", "")
	t.Setenv("COLORTERM", "truecolor")
	t.Setenv("FORCE_COLOR", "1")
	t.Setenv("CLICOLOR_FORCE", "1")

	testkit.NoTerminal(t)

	if got := os.Getenv("TERM"); got != "dumb" {
		t.Errorf("TERM = %q, want %q", got, "dumb")
	}

	if got := os.Getenv("NO_COLOR"); got != "1" {
		t.Errorf("NO_COLOR = %q, want %q", got, "1")
	}

	for _, name := range []string{"COLORTERM", "FORCE_COLOR", "CLICOLOR_FORCE"} {
		if got := os.Getenv(name); got != "" {
			t.Errorf("%s = %q, want empty string", name, got)
		}
	}
}

func TestRunScript(t *testing.T) {
	t.Setenv("HOME", "/sentinel/home")
	t.Setenv("TERM", "xterm-256color")

	testkit.RunScript(t, "testdata", func(env *testscript.Env) error {
		env.Setenv("TESTKIT_CUSTOM", "ok")

		return nil
	})
}
