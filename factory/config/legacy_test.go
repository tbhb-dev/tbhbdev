// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package config_test

import (
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/config"
)

const agyTimeoutKey = "agent.agy_timeout"

func TestDefaultsMatchPython(t *testing.T) {
	t.Parallel()

	cfg, err := config.New()
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	want := map[string]any{
		"gh_budget.hourly_limit":        300,
		"gh_budget.core_floor":          1000,
		"agent.run_memory_mib":          6144,
		"agent.review_memory_mib":       6144,
		"agent.agy_build_timeout":       3600,
		"agent.bazel_base_min_age_days": 2,
		"agent.codex.web_search.build":  "live",
		"agent.codex.web_search.review": "live",
		"agent.codex.subagent_model":    "gpt-6.1-sol",
		"harness.rule":                  "",
		"agent.launch_wait_seconds":     nil,
		"agent.sandbox.audit_dir":       nil,
		"agent.claude.default_profile":  nil,
		"scan.config":                   nil,
	}

	for name, value := range want {
		got, ok := cfg.Get(name)
		if !ok || got.Value != value || got.Origin.Layer != config.LayerDefaults {
			t.Errorf("Get(%s) = %+v, %v; want default %v", name, got, ok, value)
		}
	}
}

func TestNestedAgentSettingsLoad(t *testing.T) {
	t.Parallel()

	cfg, err := config.New(user(map[string]any{
		"agent": map[string]any{
			"agy_timeout": "15m",
			"sandbox": map[string]any{
				"path":            map[string]any{"linux": []any{"/usr/bin"}, "macos": []string{"/bin"}},
				"agy":             map[string]any{"anything": true},
				"network_domains": []any{"example.com"},
			},
			"codex":  map[string]any{"web_search": map[string]any{"review": "cached"}},
			"worker": map[string]any{"path": "/opt/worker"},
			"host":   []any{map[string]any{"name": "one"}},
			"claude": map[string]any{"default_profile": "main"},
		},
		"scan":    map[string]any{"config": "v/i/scan"},
		"harness": map[string]any{"hosts": []any{"a=build"}},
	}))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	for name, want := range map[string]string{
		agyTimeoutKey:                   "900",
		"agent.sandbox.path.linux":      "[/usr/bin]",
		"agent.sandbox.agy":             "map[anything:true]",
		"agent.codex.web_search.review": "cached",
		"agent.worker.path":             "/opt/worker",
		"agent.claude.default_profile":  "main",
		"scan.config":                   maskedValue,
		"harness.hosts":                 "[a=build]",
	} {
		got, ok := cfg.Get(name)
		if !ok || got.Display() != want || got.Origin.Layer != config.LayerUser {
			t.Errorf("Get(%s) = %q, %v; want %q from the user layer", name, got.Display(), ok, want)
		}
	}
}

func TestLegacySettingsRejectBadInput(t *testing.T) {
	t.Parallel()

	tests := map[string]struct {
		values map[string]any
		want   string
	}{
		"duration unit":     {map[string]any{agyTimeoutKey: "15d"}, "want seconds or a number ending in s, m or h"},
		"duration too long": {map[string]any{agyTimeoutKey: "169h"}, "from 1 second to 7 days"},
		"web search": {
			map[string]any{"agent.codex.web_search.build": "on"},
			"want one of live, cached, disabled",
		},
		"list item":         {map[string]any{"harness.hosts": []any{1}}, "want a list of strings"},
		"hosts not tables":  {map[string]any{"agent.host": []any{"one"}}, "want an array of tables"},
		"unknown agent key": {map[string]any{"agent.sandbox.bogus": 1}, unknownKey},
		"unknown table":     {map[string]any{"agent.bogus.key": 1}, unknownKey},
		"zero launch wait":  {map[string]any{"agent.launch_wait_seconds": 0}, "0 is outside 1 to"},
	}

	for name, testCase := range tests {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			_, err := config.New(user(testCase.values))
			if err == nil || !strings.Contains(err.Error(), testCase.want) {
				t.Errorf("New() error = %v; want it to contain %q", err, testCase.want)
			}
		})
	}
}

func TestReviewMemoryInheritsBuildMemory(t *testing.T) {
	t.Parallel()

	const runKey, reviewKey = "agent.run_memory_mib", "agent.review_memory_mib"

	build := func(source string, values map[string]any) config.Input {
		return config.Input{Layer: config.LayerLocal, Source: source, Values: values}
	}
	low, high := build("low.toml", map[string]any{runKey: 3072}), build("high.toml", map[string]any{runKey: 4096})
	both := build("both.toml", map[string]any{runKey: 3072, reviewKey: 2048})
	tests := map[string]struct {
		wantSource string
		inputs     []config.Input
		wantReview int
	}{
		"omitted review follows build":    {"low.toml", []config.Input{low}, 3072},
		"highest build layer wins":        {"high.toml", []config.Input{low, high}, 4096},
		"explicit review survives layers": {"both.toml", []config.Input{both, high}, 2048},
	}

	for name, testCase := range tests {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			cfg, err := config.New(testCase.inputs...)
			got, _ := cfg.Get(reviewKey)

			if err != nil || got.Value != testCase.wantReview || got.Origin.Source != testCase.wantSource {
				t.Errorf("review memory = %+v, %v; want %d from %s", got, err, testCase.wantReview, testCase.wantSource)
			}
		})
	}
}
