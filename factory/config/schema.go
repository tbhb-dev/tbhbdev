// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package config

import (
	"strconv"
	"strings"
)

// Kind is the native type a key accepts.
type Kind int

// The native types a key can declare.
const (
	KindInt Kind = iota + 1
	KindString
	KindBool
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
	keyGitHubTimeout          = "cli.github_timeout"
	keyHourlyLimit            = "gh_budget.hourly_limit"
	keyCoreFloor              = "gh_budget.core_floor"
	keyOpAccount              = "op.account"
	keyConnectEndpoints       = "connect.endpoints"
	keyAdminVault             = "admin.vault"
	keyAdminItem              = "admin.item"
	keyAdminProtectedRepos    = "admin.protected_repositories"
	keyAnalyticsHost          = "analytics.host"
	keyAnalyticsPort          = "analytics.port"
	keyAnalyticsDatabase      = "analytics.database"
	keyAnalyticsUser          = "analytics.user"
	keyAnalyticsFile          = "analytics.password_file"
	keyAnalyticsReaderFile    = "analytics.reader_password_file"
	keyAnalyticsGrafanaFile   = "analytics.grafana_password_file"
	keyAnalyticsLoaderFile    = "analytics.loader_password_file"
	keyAnalyticsOwnerRole     = "analytics.owner_role"
	keyAnalyticsLoaderRole    = "analytics.loader_role"
	keyAnalyticsReaderRole    = "analytics.reader_role"
	keyAnalyticsGrafanaRole   = "analytics.grafana_role"
	keyAnalyticsLoaderEnabled = "analytics.loader_enabled"
)

const (
	defaultGitHubTimeout = 30
	defaultHourlyLimit   = 300
	defaultCoreFloor     = 1000
	defaultAnalyticsPort = 5432
	defaultAnalyticsDB   = "analytics"
	maxGitHubTimeout     = 600
	maxBudgetValue       = 15000
	maxAnalyticsPort     = 65535
)

func stringKey(name, def string, secret bool) Key {
	return Key{
		Name:     name,
		Kind:     KindString,
		Default:  def,
		Choices:  nil,
		Min:      0,
		Max:      0,
		Secret:   secret,
		RepoSafe: false,
	}
}

// nonBlank makes a string key refuse a value with no non-space character.
func nonBlank(key Key) Key {
	key.Min = 1

	return key
}

func intKey(name string, def, minVal, maxVal int, repoSafe bool) Key {
	return Key{
		Name: name, Kind: KindInt, Default: def, Choices: nil, Min: minVal, Max: maxVal, Secret: false,
		RepoSafe: repoSafe,
	}
}

func stringsKey(name string, minLen int) Key {
	return Key{
		Name: name, Kind: KindStrings, Default: []string{}, Choices: nil, Min: minLen, Max: 0, Secret: false,
		RepoSafe: false,
	}
}

// cliModule registers the settings of the Go command-line tool and the environment variables that feed them.
func cliModule() Module {
	return Module{Keys: cliKeys(), Env: []Binding{
		{Env: "TBHBDEV_GITHUB_TIMEOUT", Flag: "", Key: keyGitHubTimeout, Parse: secondsText},
		{Env: "", Flag: "github-timeout", Key: keyGitHubTimeout, Parse: nil},
		{Env: "PGPORT", Flag: "", Key: keyAnalyticsPort, Parse: integerText},
		{Env: "PGHOST", Flag: "", Key: keyAnalyticsHost, Parse: nil},
		{Env: "PGDATABASE", Flag: "", Key: keyAnalyticsDatabase, Parse: nil},
		{Env: "PGUSER", Flag: "", Key: keyAnalyticsUser, Parse: nil},
	}}
}

// integerText reads a whole number and leaves other text for the key's type check to refuse.
func integerText(text string) any {
	number, err := strconv.Atoi(text)
	if err != nil {
		return text
	}

	return number
}

// secondsText reads a whole number of seconds with an optional trailing s.
func secondsText(text string) any {
	return integerText(strings.TrimSuffix(text, "s"))
}

func cliKeys() []Key {
	return []Key{
		intKey(keyGitHubTimeout, defaultGitHubTimeout, 1, maxGitHubTimeout, true),
		intKey(keyHourlyLimit, defaultHourlyLimit, 0, maxBudgetValue, false),
		intKey(keyCoreFloor, defaultCoreFloor, 0, maxBudgetValue, false),
		stringKey(keyOpAccount, "", false),
		stringsKey(keyConnectEndpoints, 1),
		stringKey(keyAdminVault, "", false),
		stringKey(keyAdminItem, "", false),
		stringsKey(keyAdminProtectedRepos, 0),
		nonBlank(stringKey(keyAnalyticsHost, "localhost", false)),
		intKey(keyAnalyticsPort, defaultAnalyticsPort, 1, maxAnalyticsPort, false),
		nonBlank(stringKey(keyAnalyticsDatabase, defaultAnalyticsDB, false)),
		nonBlank(stringKey(keyAnalyticsUser, "analytics_owner", false)),
		nonBlank(stringKey(keyAnalyticsFile, "", true)),
		nonBlank(stringKey(keyAnalyticsReaderFile, "", true)),
		nonBlank(stringKey(keyAnalyticsGrafanaFile, "", true)),
		nonBlank(stringKey(keyAnalyticsLoaderFile, "", true)),
		nonBlank(stringKey(keyAnalyticsOwnerRole, "analytics_owner", false)),
		nonBlank(stringKey(keyAnalyticsLoaderRole, "analytics_loader", false)),
		nonBlank(stringKey(keyAnalyticsReaderRole, "analytics_reader", false)),
		nonBlank(stringKey(keyAnalyticsGrafanaRole, "grafana_reader", false)),
		{
			Name:     keyAnalyticsLoaderEnabled,
			Kind:     KindBool,
			Default:  false,
			Choices:  nil,
			Min:      0,
			Max:      0,
			Secret:   false,
			RepoSafe: false,
		},
	}
}
