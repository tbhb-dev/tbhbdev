// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package config

import (
	"math"
	"slices"
)

const (
	defaultRunMemoryMiB   = 6 * 1024
	defaultBuildTimeout   = 3600
	defaultBaseMinAgeDays = 2
	defaultSubagentModel  = "gpt-6.1-sol"
	defaultWebSearch      = "live"
	maxDurationSeconds    = 7 * 24 * 3600
	maxPositive           = math.MaxInt32
	tableAgent            = "agent."
	tableSandbox          = "agent.sandbox."
	tableSearch           = "agent.codex.web_search."
	runMemoryKey          = tableAgent + "run_memory_mib"
	reviewMemoryKey       = tableAgent + "review_memory_mib"
)

func declare(name string, kind Kind, def any) Key {
	return Key{
		Name: name, Kind: kind, Default: def, Choices: nil, Min: 0, Max: 0, Secret: false, RepoSafe: false,
	}
}

func positive(name string, def any) Key {
	key := declare(name, KindInt, def)
	key.Min, key.Max = 1, maxPositive

	return key
}

func reference(name string) Key {
	key := declare(name, KindString, nil)
	key.Secret = true

	return key
}

func search(name string) Key {
	key := declare(name, KindString, defaultWebSearch)
	key.Choices = []string{"live", "cached", "disabled"}

	return key
}

// legacyKeys declares the settings the Python tool reads from the agent, harness and scan tables.
// A key with no default is required by its reader. Reference keys hold secret references.
func legacyKeys() []Key {
	return slices.Concat(agentKeys(), compatKeys(), []Key{
		declare("harness.rule", KindString, ""),
		declare("harness.hosts", KindStrings, []string{}),
		reference("scan.config"),
	})
}

func agentKeys() []Key {
	return []Key{
		positive(tableAgent+"launch_wait_seconds", nil),
		declare(tableAgent+"agy_timeout", KindDuration, nil),
		declare(tableAgent+"agy_build_timeout", KindDuration, defaultBuildTimeout),
		positive(tableAgent+"kill_grace_seconds", nil),
		positive(tableAgent+"max_run_minutes", nil),
		positive(runMemoryKey, defaultRunMemoryMiB),
		positive(reviewMemoryKey, nil),
		positive(tableAgent+"bazel_base_min_age_days", defaultBaseMinAgeDays),
		declare(tableAgent+"sockets_dir", KindString, nil),
		declare(tableAgent+"otel.endpoint", KindString, nil),
		declare(tableAgent+"worker.path", KindString, nil),
		declare(tableAgent+"host", KindTables, nil),
		declare(tableSandbox+"audit_dir", KindString, nil),
		declare(tableSandbox+"path.linux", KindStrings, nil),
		declare(tableSandbox+"path.macos", KindStrings, nil),
		declare(tableSandbox+"host_path", KindStrings, nil),
		declare(tableSandbox+"network_domains", KindStrings, nil),
		search(tableSearch + "build"),
		search(tableSearch + "review"),
		declare(tableAgent+"codex.subagent_model", KindString, defaultSubagentModel),
		declare(tableAgent+"claude.default_profile", KindString, nil),
	}
}

// compatKeys declares settings Python accepts without reading, so existing configs keep loading.
func compatKeys() []Key {
	names := []string{
		"sandbox.write_roots", "sandbox.denied_home_paths", "sandbox.agy", "sandbox.codex_network_proxy_opt_out",
		"sandbox.agy_unsandboxed_opt_out", "sandbox.codex_unsandboxed_opt_out", "host_tag", "public_repos",
		"ssh_connect_timeout", "ssh_keepalive_seconds", "ssh_keepalive_count_max",
	}
	keys := make([]Key, 0, len(names))

	for _, name := range names {
		keys = append(keys, declare(tableAgent+name, KindAny, nil))
	}

	return keys
}
