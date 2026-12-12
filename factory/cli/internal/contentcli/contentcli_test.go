// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package contentcli

import (
	"slices"
	"testing"
)

func TestGHEnvKeepsTheCredentialKeysAndTheWholePath(t *testing.T) {
	t.Parallel()

	environ := []string{
		"HOME=agent-home",
		"XDG_CONFIG_HOME=agent-config",
		"GH_CONFIG_DIR=run-gh",
		"PATH=shim-dir:real-dir",
		"GH_TOKEN=leak",
		"OTHER=1",
	}
	want := []string{
		"HOME=agent-home",
		"XDG_CONFIG_HOME=agent-config",
		"GH_CONFIG_DIR=run-gh",
		"PATH=shim-dir:real-dir",
	}

	got := ghEnv(environ)
	if !slices.Equal(got, want) {
		t.Fatalf("ghEnv() = %v, want %v", got, want)
	}
}
