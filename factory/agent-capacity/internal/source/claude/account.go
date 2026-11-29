// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package claude

import (
	"encoding/json"
	"os"
	"path/filepath"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/spool"
)

const unknownAccount = "unknown"

// ResolveAccount returns the label for the signed-in Claude account from
// CLAUDE_CONFIG_DIR/.claude.json (or ~/.claude.json) mapped through
// AGENT_CAPACITY_CLAUDE_ACCOUNTS, or "unknown" when unreadable or unmapped.
func ResolveAccount() string {
	path, ok := claudeConfigPath()
	if !ok {
		return unknownAccount
	}

	data, err := os.ReadFile(path)
	if err != nil {
		return unknownAccount
	}

	var root map[string]json.RawMessage
	if json.Unmarshal(data, &root) != nil {
		return unknownAccount
	}

	var oauth map[string]json.RawMessage
	if json.Unmarshal(root["oauthAccount"], &oauth) != nil {
		return unknownAccount
	}

	var uuid string
	if json.Unmarshal(oauth["accountUuid"], &uuid) != nil || uuid == "" {
		return unknownAccount
	}

	raw := os.Getenv("AGENT_CAPACITY_CLAUDE_ACCOUNTS")
	if raw == "" {
		return unknownAccount
	}

	var table map[string]string
	if json.Unmarshal([]byte(raw), &table) != nil {
		return unknownAccount
	}

	label, found := table[uuid]
	if !found || !spool.ValidAlias(label) {
		return unknownAccount
	}

	return label
}

func claudeConfigPath() (string, bool) {
	if dir := os.Getenv("CLAUDE_CONFIG_DIR"); dir != "" {
		return filepath.Join(dir, ".claude.json"), true
	}

	home, err := os.UserHomeDir()
	if err != nil || home == "" {
		return "", false
	}

	return filepath.Join(home, ".claude.json"), true
}
