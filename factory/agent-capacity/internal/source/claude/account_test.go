// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package claude_test

import (
	"os"
	"path/filepath"
	"testing"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/source/claude"
)

const (
	syntheticPrimaryUUID   = "00000000-0000-4000-8000-000000000001"
	syntheticSecondaryUUID = "00000000-0000-4000-8000-000000000002"
	syntheticAccountsTable = `{"` + syntheticPrimaryUUID + `":"claude-primary","` +
		syntheticSecondaryUUID + `":"claude-secondary"}`
)

func writeAccountConfig(t *testing.T, dir, content string) {
	t.Helper()
	require.NoError(t, os.WriteFile(filepath.Join(dir, ".claude.json"), []byte(content), 0o600))
}

func TestResolveAccount(t *testing.T) {
	configDir := t.TempDir()
	t.Setenv("CLAUDE_CONFIG_DIR", configDir)
	t.Setenv("AGENT_CAPACITY_CLAUDE_ACCOUNTS", syntheticAccountsTable)

	// V1: fixture identity for claude-secondary gives the label claude-secondary.
	writeAccountConfig(t, configDir, `{"oauthAccount":{"accountUuid":"`+syntheticSecondaryUUID+`"}}`)
	assert.Equal(t, "claude-secondary", claude.ResolveAccount())

	// Unmapped, missing, empty, or malformed config gets unknown.
	for _, content := range []string{
		`{"oauthAccount":{"accountUuid":"00000000-0000-4000-8000-000000000099"}}`,
		`{}`, `{"oauthAccount":{}}`, `{"oauthAccount":{"accountUuid":""}}`, `{`,
	} {
		writeAccountConfig(t, configDir, content)
		assert.Equal(t, "unknown", claude.ResolveAccount())
	}

	require.NoError(t, os.Remove(filepath.Join(configDir, ".claude.json")))
	assert.Equal(t, "unknown", claude.ResolveAccount())

	// Fallback to HOME/.claude.json when CLAUDE_CONFIG_DIR is empty.
	homeDir := t.TempDir()
	t.Setenv("CLAUDE_CONFIG_DIR", "")
	t.Setenv("HOME", homeDir)
	writeAccountConfig(t, homeDir, `{"oauthAccount":{"accountUuid":"`+syntheticPrimaryUUID+`"}}`)
	assert.Equal(t, "claude-primary", claude.ResolveAccount())

	// Missing or invalid table gets unknown.
	for _, table := range []string{"", `{`, `{"` + syntheticPrimaryUUID + `":"bad@alias"}`} {
		t.Setenv("AGENT_CAPACITY_CLAUDE_ACCOUNTS", table)
		assert.Equal(t, "unknown", claude.ResolveAccount())
	}

	// Unresolvable home directory gets unknown.
	t.Setenv("HOME", "")
	assert.Equal(t, "unknown", claude.ResolveAccount())
}
