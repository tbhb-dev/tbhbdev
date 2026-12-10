// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package session

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestLaunchRefusesAmbiguousSettingsKeys(t *testing.T) {
	t.Parallel()

	data, err := os.ReadFile("testdata/ambiguous-settings-keys.json")
	must(t, err)

	var tests map[string]string
	must(t, json.Unmarshal(data, &tests))

	for name, content := range tests {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			fixtureValue := setup(t, vendorClaude)
			path := filepath.Join(fixtureValue.options.directory(), settingsPath)
			must(t, os.WriteFile(path, []byte(content), 0o600))
			wantRefusedLaunch(t, fixtureValue)
		})
	}
}

func TestLaunchRefusesDuplicateKeysWithValidValues(t *testing.T) {
	t.Parallel()

	cases, readErr := os.ReadFile("testdata/duplicate-settings-keys.json")
	must(t, readErr)

	var tests map[string][2]string
	must(t, json.Unmarshal(cases, &tests))

	for name, change := range tests {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			fixtureValue := setup(t, vendorClaude)
			path := filepath.Join(fixtureValue.options.directory(), settingsPath)

			data, err := os.ReadFile(path)
			must(t, err)

			changed := strings.Replace(string(data), change[0], change[1], 1)
			if changed == string(data) {
				t.Fatal("the rendered settings lack", change[0])
			}

			//nolint:gosec // The test rewrites its own temporary file.
			must(t, os.WriteFile(path, []byte(changed), 0o600))
			wantRefusedLaunch(t, fixtureValue)
		})
	}
}

func TestOneRunnerPerAlias(t *testing.T) {
	t.Parallel()
	fixtureValue := setup(t, vendorClaude)
	cancel, _ := fixtureValue.run(t)
	fixtureValue.until(t, func() bool { return len(fixtureValue.calls(t)) == 2 })

	checkRunnerExit(t, fixtureValue, 1)

	if len(fixtureValue.calls(t)) != 2 {
		t.Fatal("duplicate vendor")
	}

	info, err := os.Stat(filepath.Join(fixtureValue.options.directory(), ".runner.lock"))
	must(t, err)

	if info.Mode() != 0o600 {
		t.Fatalf("lock file mode %v, want -rw-------", info.Mode())
	}

	cancel()
}

func TestAliasLockContention(t *testing.T) {
	t.Parallel()

	const aliasDirEnv = "AGENT_CAPACITY_TEST_LOCK_DIR"

	if dir := os.Getenv(aliasDirEnv); dir != "" {
		root, err := os.OpenRoot(dir)
		must(t, err)

		defer root.Close()

		_, err = lockAlias(root)
		if !errors.Is(err, ErrArguments) {
			t.Fatalf("contended lock error = %v, want %v", err, ErrArguments)
		}

		return
	}

	dir := t.TempDir()
	root, err := os.OpenRoot(dir)
	must(t, err)

	defer root.Close()

	lock, err := lockAlias(root)
	must(t, err)

	defer lock.Close()

	executable, err := os.Executable()
	must(t, err)

	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()

	child := exec.CommandContext(ctx, executable, "-test.run=^TestAliasLockContention$")

	child.Env = append(os.Environ(), aliasDirEnv+"="+dir)

	output, err := child.CombinedOutput()
	if err != nil {
		t.Fatalf("contender failed to refuse the lock before release: %v\n%s", err, output)
	}
}
