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

	var cfg struct {
		OAuthAccount *struct {
			AccountUUID string `json:"accountUuid"` //nolint:tagliatelle // Claude config uses camelCase.
		} `json:"oauthAccount"` //nolint:tagliatelle // Claude config uses camelCase.
	}
	if json.Unmarshal(data, &cfg) != nil || cfg.OAuthAccount == nil || cfg.OAuthAccount.AccountUUID == "" {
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

	label, found := table[cfg.OAuthAccount.AccountUUID]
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
