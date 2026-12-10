// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package config

import (
	"slices"
	"testing"
)

// pythonKeys lists the settings the Python tool reads from its user config tables. Compare with the
// `only(...)` lists in tbhbdev.config.agent and the `userconfig` readers of `[harness]`, `[scan]` and
// `[gh_budget]`. Credentials accounts and Claude profiles have no fixed names and follow in a later change.
func pythonKeys() []string {
	return []string{
		"gh_budget.hourly_limit", "gh_budget.core_floor", "harness.rule", "harness.hosts", "scan.config",
		"agent.launch_wait_seconds", "agent.agy_timeout", "agent.agy_build_timeout", "agent.kill_grace_seconds",
		"agent.max_run_minutes", "agent.run_memory_mib", "agent.review_memory_mib", "agent.bazel_base_min_age_days",
		"agent.sockets_dir", "agent.otel.endpoint", "agent.worker.path", "agent.host", "agent.host_tag",
		"agent.public_repos", "agent.ssh_connect_timeout", "agent.ssh_keepalive_seconds",
		"agent.ssh_keepalive_count_max", "agent.sandbox.audit_dir", "agent.sandbox.path.linux",
		"agent.sandbox.path.macos", "agent.sandbox.host_path", "agent.sandbox.network_domains",
		"agent.sandbox.write_roots", "agent.sandbox.denied_home_paths", "agent.sandbox.agy",
		"agent.sandbox.codex_network_proxy_opt_out", "agent.sandbox.agy_unsandboxed_opt_out",
		"agent.sandbox.codex_unsandboxed_opt_out", "agent.codex.web_search.build", "agent.codex.web_search.review",
		"agent.codex.subagent_model", "agent.claude.default_profile",
	}
}

func TestRegistryCoversPythonReadersBothWays(t *testing.T) {
	t.Parallel()

	keys := Default().keys
	python := pythonKeys()
	outsideScope := []string{
		"cli.github_timeout", "op.account", "connect.endpoints", "admin.vault", "admin.item",
		"admin.protected_repositories", "analytics.host", "analytics.port", "analytics.database",
		"analytics.user", "analytics.password_file", "analytics.reader_password_file",
		"analytics.grafana_password_file", "analytics.loader_password_file", "analytics.owner_role",
		"analytics.loader_role", "analytics.reader_role", "analytics.grafana_role",
		"analytics.loader_enabled",
	} // read by other tables' readers

	for _, name := range python {
		if _, found := keys[name]; !found {
			t.Errorf("Python reads %s, but the registry lacks it", name)
		}
	}

	for name := range keys {
		if !slices.Contains(python, name) && !slices.Contains(outsideScope, name) {
			t.Errorf("registry declares %s, which no Python reader reads", name)
		}
	}
}
