// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package claude

import (
	"os"
	"path/filepath"
	"testing"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

const (
	syntheticPrimaryUUID   = "00000000-0000-4000-8000-000000000001"
	syntheticSecondaryUUID = "00000000-0000-4000-8000-000000000002"
	syntheticAccountsTable = `{"` + syntheticPrimaryUUID + `":"claude-primary","` +
		syntheticSecondaryUUID + `":"claude-secondary"}`
)

func TestResolveAccount(t *testing.T) {
	configDir := t.TempDir()
	t.Setenv("CLAUDE_CONFIG_DIR", configDir)
	t.Setenv("AGENT_CAPACITY_CLAUDE_ACCOUNTS", syntheticAccountsTable)

	// V1: fixture identity for claude-secondary gives the label claude-secondary.
	require.NoError(
		t,
		os.WriteFile(
			filepath.Join(configDir, ".claude.json"),
			[]byte(`{"oauthAccount":{"accountUuid":"`+syntheticSecondaryUUID+`"}}`),
			0o600,
		),
	)
	assert.Equal(t, "claude-secondary", ResolveAccount())

	// Unmapped UUID gets unknown.
	require.NoError(
		t,
		os.WriteFile(
			filepath.Join(configDir, ".claude.json"),
			[]byte(`{"oauthAccount":{"accountUuid":"00000000-0000-4000-8000-000000000099"}}`),
			0o600,
		),
	)
	assert.Equal(t, "unknown", ResolveAccount())

	// Missing oauthAccount or empty UUID gets unknown.
	require.NoError(t, os.WriteFile(filepath.Join(configDir, ".claude.json"), []byte(`{}`), 0o600))
	assert.Equal(t, "unknown", ResolveAccount())

	// Malformed JSON gets unknown.
	require.NoError(t, os.WriteFile(filepath.Join(configDir, ".claude.json"), []byte(`{`), 0o600))
	assert.Equal(t, "unknown", ResolveAccount())

	// Missing config file gets unknown.
	require.NoError(t, os.Remove(filepath.Join(configDir, ".claude.json")))
	assert.Equal(t, "unknown", ResolveAccount())

	// Fallback to HOME/.claude.json when CLAUDE_CONFIG_DIR is empty.
	homeDir := t.TempDir()
	t.Setenv("CLAUDE_CONFIG_DIR", "")
	t.Setenv("HOME", homeDir)
	require.NoError(
		t,
		os.WriteFile(
			filepath.Join(homeDir, ".claude.json"),
			[]byte(`{"oauthAccount":{"accountUuid":"`+syntheticPrimaryUUID+`"}}`),
			0o600,
		),
	)
	assert.Equal(t, "claude-primary", ResolveAccount())

	// Missing or invalid table gets unknown.
	t.Setenv("AGENT_CAPACITY_CLAUDE_ACCOUNTS", "")
	assert.Equal(t, "unknown", ResolveAccount())
	t.Setenv("AGENT_CAPACITY_CLAUDE_ACCOUNTS", `{`)
	assert.Equal(t, "unknown", ResolveAccount())
	t.Setenv("AGENT_CAPACITY_CLAUDE_ACCOUNTS", `{"`+syntheticPrimaryUUID+`":"bad@alias"}`)
	assert.Equal(t, "unknown", ResolveAccount())
}
