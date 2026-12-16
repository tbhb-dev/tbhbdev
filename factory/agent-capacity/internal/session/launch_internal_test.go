// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package session

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestLaunchAcceptsLegacyStatusLine(t *testing.T) {
	t.Parallel()

	fixtureValue := setup(t, vendorClaude)
	alias, err := fixtureValue.options.openAlias()
	must(t, err)
	t.Cleanup(func() { must(t, alias.Close()) })

	data, err := alias.ReadFile(settingsPath)
	must(t, err)

	changed := strings.Replace(string(data), "--source=", "--account=", 1)
	if changed == string(data) {
		t.Fatal("the rendered settings lack --source")
	}

	must(t, alias.WriteFile(settingsPath, []byte(changed), 0o600))

	state := stateFor(t, fixtureValue)
	must(t, state.launch())
}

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
