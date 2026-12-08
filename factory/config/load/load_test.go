// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package load_test

import (
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/config/load"
)

const timeoutKey = "cli.github_timeout"

func TestLayers(t *testing.T) {
	t.Parallel()

	root := t.TempDir()

	var options load.Options

	options.Home, options.Root = root, root
	options.GitDir, options.CommonDir = filepath.Join(root, "git"), filepath.Join(root, "common")
	options.Env = map[string]string{
		"XDG_CONFIG_DIRS": "relative:" + filepath.Join(root, "system"),
		"XDG_CONFIG_HOME": "relative",
	}

	var got strings.Builder

	record := func(key string) {
		cfg, err := load.Read(options)
		if err != nil {
			fmt.Fprintln(&got, err)

			return
		}

		value, _ := cfg.Get(key)
		fmt.Fprintf(&got, "%s %v %s %s\n", key, value.Value, value.Origin.Layer, value.Origin.Source)
	}

	record(timeoutKey)

	for index, path := range []string{
		"system/tbhbdev/config.toml", ".config/tbhbdev/config.toml", ".tbhbdev/config.toml",
		"common/tbhbdev/config.toml", "git/tbhbdev/config.worktree.toml",
	} {
		write(t, root, path, fmt.Sprintf("[cli]\ngithub_timeout = %d\n", index+1))
		record(timeoutKey)
	}

	options.Env["TBHBDEV_GITHUB_TIMEOUT"] = "6s"

	record(timeoutKey)

	options.Flags = map[string]any{"github-timeout": 7}

	record(timeoutKey)

	write(t, root, "common/tbhbdev/config.toml", "[harness]\nhosts = ['one']\n")
	record("harness.hosts")
	write(t, root, "git/tbhbdev/config.worktree.toml", "[harness]\nhosts = []\n")
	record("harness.hosts")

	const committed = ".tbhbdev/config.toml"
	write(t, root, committed, "[analytics]\npassword_file = '/secret'\n[cli]\ngithub_timeout = true\nmissing = 1\n")
	write(t, root, "git/tbhbdev/config.worktree.toml", "[harness]\nhosts = [1]\n")
	record(timeoutKey)
	write(t, root, committed, "[cli\n")
	record(timeoutKey)

	options.Replacement = filepath.Join(root, "missing.toml")

	record(timeoutKey)

	want, err := os.ReadFile("testdata/load.golden")
	if err != nil {
		t.Fatal(err)
	}

	if actual := strings.ReplaceAll(got.String(), root, "$root"); actual != string(want) {
		t.Errorf("got:\n%s\nwant:\n%s", actual, want)
	}
}

// TestSharedFixtures reads the analytics tables the CUE schema and the Python reader also read.
func TestSharedFixtures(t *testing.T) {
	t.Parallel()

	dir := filepath.Join("..", "..", "cli", "schemas", "testdata", "analytics-settings")

	fixtures := os.DirFS(dir)

	names, err := fs.Glob(fixtures, "*.toml")
	if err != nil || len(names) == 0 {
		t.Fatalf("no fixtures in %s: %v", dir, err)
	}

	for _, fixture := range names {
		name := strings.TrimSuffix(fixture, ".toml")

		t.Run(name, func(t *testing.T) {
			t.Parallel()

			loadErr := readFixture(t, fixtures, fixture)
			if valid := strings.HasPrefix(name, "valid_"); valid != (loadErr == nil) {
				t.Errorf("valid fixture = %t, error = %v", valid, loadErr)
			}
		})
	}
}

// readFixture loads one analytics table as a user config file and returns the loader's error.
func readFixture(t *testing.T, fixtures fs.FS, file string) error {
	t.Helper()

	table, err := fs.ReadFile(fixtures, file)
	if err != nil {
		t.Fatal(err)
	}

	root := t.TempDir()

	home, err := os.OpenRoot(root)
	if err != nil {
		t.Fatal(err)
	}

	err = home.MkdirAll(".config/tbhbdev", 0o700)
	if err != nil {
		t.Fatal(err)
	}

	err = home.WriteFile(".config/tbhbdev/config.toml", append([]byte("[analytics]\n"), table...), 0o600)
	if err != nil {
		t.Fatal(err)
	}

	var options load.Options

	options.Home, options.Root = root, root
	options.Env = map[string]string{"XDG_CONFIG_HOME": "relative"}

	_, err = load.Read(options)
	if err != nil {
		return fmt.Errorf("read fixture %s: %w", file, err)
	}

	return nil
}

func write(t *testing.T, root, name, content string) {
	t.Helper()

	path := filepath.Join(root, name)

	err := os.MkdirAll(filepath.Dir(path), 0o700)
	if err != nil {
		t.Fatal(err)
	}

	err = os.WriteFile(path, []byte(content), 0o600)
	if err != nil {
		t.Fatal(err)
	}
}
