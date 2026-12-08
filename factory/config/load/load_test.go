// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package load_test

import (
	"fmt"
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
