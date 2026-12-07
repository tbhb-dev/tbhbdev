// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package config

import "slices"

// Kind is the native type a key accepts.
type Kind int

// The native types a key can declare.
const (
	KindInt Kind = iota + 1
	KindString
	KindStrings
	KindDuration
	KindTables
	KindAny
)

// Key declares one setting: its type, default, bounds and where it may appear.
type Key struct {
	Default any
	Name    string
	Choices []string
	Kind    Kind
	Min     int
	Max     int
	// Secret marks a credential reference or path. Layer 4 refuses it and display masks it.
	Secret bool
	// RepoSafe puts the key on the layer 4 allowlist. Every new key is denied there by default.
	RepoSafe bool
}

const (
	keyGitHubTimeout = "cli.github_timeout"
	keyHourlyLimit   = "gh_budget.hourly_limit"
	keyCoreFloor     = "gh_budget.core_floor"
	keyAnalyticsFile = "analytics.password_file"
)

const (
	defaultGitHubTimeout = 30
	defaultHourlyLimit   = 300
	defaultCoreFloor     = 1000
	maxGitHubTimeout     = 600
	maxBudgetValue       = 15000
)

// schema returns the closed key registry by name.
func schema() map[string]Key {
	keys := slices.Concat(legacyKeys(), []Key{
		{
			Name:     keyGitHubTimeout,
			Kind:     KindInt,
			Default:  defaultGitHubTimeout,
			Choices:  nil,
			Min:      1,
			Max:      maxGitHubTimeout,
			Secret:   false,
			RepoSafe: true,
		},
		{
			Name:     keyHourlyLimit,
			Kind:     KindInt,
			Default:  defaultHourlyLimit,
			Choices:  nil,
			Min:      0,
			Max:      maxBudgetValue,
			Secret:   false,
			RepoSafe: false,
		},
		{
			Name:     keyCoreFloor,
			Kind:     KindInt,
			Default:  defaultCoreFloor,
			Choices:  nil,
			Min:      0,
			Max:      maxBudgetValue,
			Secret:   false,
			RepoSafe: false,
		},
		{
			Name: keyAnalyticsFile, Kind: KindString, Default: "", Choices: nil, Min: 0, Max: 0, Secret: true,
			RepoSafe: false,
		},
	})
	byName := make(map[string]Key, len(keys))

	for _, key := range keys {
		byName[key.Name] = key
	}

	return byName
}
