// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package testkit provides isolated home, terminal, and testscript helpers for factory tests.
package testkit

import (
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/rogpeppe/go-internal/testscript"
)

const dirPerm = 0o750

func xdgDirs(home string) map[string]string {
	return map[string]string{
		"XDG_CACHE_HOME":  filepath.Join(home, ".cache"),
		"XDG_CONFIG_HOME": filepath.Join(home, ".config"),
		"XDG_DATA_HOME":   filepath.Join(home, ".local", "share"),
		"XDG_STATE_HOME":  filepath.Join(home, ".local", "state"),
	}
}

func ensureHomeDirs(home string) (map[string]string, error) {
	dirs := xdgDirs(home)

	err := os.MkdirAll(home, dirPerm)
	if err != nil {
		return nil, fmt.Errorf("create home directory %q: %w", home, err)
	}

	for _, dir := range dirs {
		err = os.MkdirAll(dir, dirPerm)
		if err != nil {
			return nil, fmt.Errorf("create XDG directory %q: %w", dir, err)
		}
	}

	return dirs, nil
}

// IsolatedHome creates a temporary home directory and XDG subdirectories and configures
// HOME and XDG_* environment variables for the duration of the test.
func IsolatedHome(t *testing.T) string {
	t.Helper()

	home := t.TempDir()

	dirs, err := ensureHomeDirs(home)
	if err != nil {
		t.Fatalf("prepare isolated home: %v", err)
	}

	t.Setenv("HOME", home)

	for name, dir := range dirs {
		t.Setenv(name, dir)
	}

	return home
}

// NoTerminal configures environment variables to disable interactive terminal and color output
// for the duration of the test.
func NoTerminal(t *testing.T) {
	t.Helper()

	t.Setenv("TERM", "dumb")
	t.Setenv("NO_COLOR", "1")
	t.Setenv("COLORTERM", "")
	t.Setenv("FORCE_COLOR", "")
	t.Setenv("CLICOLOR_FORCE", "")
}

// Setup gives scripts an isolated home, temporary directory, and PATH with only sh and env.
// It preserves testscript's built-in variables and the Go coverage output directory.
func Setup(env *testscript.Env) error {
	home := filepath.Join(env.WorkDir, "home")

	dirs, err := ensureHomeDirs(home)
	if err != nil {
		return err
	}

	bin := filepath.Join(env.WorkDir, ".bin")

	err = os.MkdirAll(bin, dirPerm)
	if err != nil {
		return fmt.Errorf("create script tool directory: %w", err)
	}

	for _, tool := range []string{"/bin/sh", "/usr/bin/env"} {
		link := filepath.Join(bin, filepath.Base(tool))

		err = os.Symlink(tool, link)
		if err != nil {
			return fmt.Errorf("add script tool %q: %w", tool, err)
		}
	}

	env.Vars = slices.DeleteFunc(env.Vars, func(variable string) bool {
		name, _, _ := strings.Cut(variable, "=")
		switch name {
		case "WORK", "TMPDIR", "GOTRACEBACK", "GOCOVERDIR", "devnull", "/", ":", "$", "exe":
			return false
		default:
			return true
		}
	})
	env.Setenv("PATH", bin)
	env.Setenv("HOME", home)

	for name, dir := range dirs {
		env.Setenv(name, dir)
	}

	env.Setenv("TERM", "dumb")
	env.Setenv("NO_COLOR", "1")
	env.Setenv("COLORTERM", "")
	env.Setenv("FORCE_COLOR", "")
	env.Setenv("CLICOLOR_FORCE", "")

	return nil
}

// RunScript runs the testscript files in dir with the isolated environment from Setup.
// If setup is non-nil, it is invoked after the base environment is configured.
func RunScript(t *testing.T, dir string, setup func(*testscript.Env) error) {
	t.Helper()

	var params testscript.Params

	params.Dir = dir
	params.Setup = func(env *testscript.Env) error {
		err := Setup(env)
		if err != nil {
			return err
		}

		if setup != nil {
			return setup(env)
		}

		return nil
	}

	testscript.Run(t, params)
}
