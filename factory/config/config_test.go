// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package config_test

import (
	"path/filepath"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/config"
)

const (
	userSource       = "user.toml"
	repositorySource = "repo.toml"
	worktreeSource   = "worktree.toml"
	timeoutKey       = "cli.github_timeout"
	hourlyLimitKey   = "gh_budget.hourly_limit"
	coreFloorKey     = "gh_budget.core_floor"
	analyticsFileKey = "analytics.password_file"
	maskedValue      = "********"
	unknownKey       = "unknown key"
)

func user(values map[string]any) config.Input {
	return config.Input{Layer: config.LayerUser, Source: userSource, Values: values}
}

func TestNewLoadsDefaults(t *testing.T) {
	t.Parallel()

	cfg, err := config.New()
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	got, ok := cfg.Get(timeoutKey)
	if !ok || got.Value != 30 || got.Origin.Layer != config.LayerDefaults {
		t.Errorf("Get(cli.github_timeout) = %+v, %v; want default 30", got, ok)
	}
}

func TestNewMergesNestedValuesAndKeepsOrigins(t *testing.T) {
	t.Parallel()

	cfg, err := config.New(
		user(map[string]any{"gh_budget": map[string]any{"hourly_limit": int64(4000)}}),
		config.Input{
			Layer:  config.LayerRepository,
			Source: repositorySource,
			Values: map[string]any{timeoutKey: 90},
		},
	)
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	limit, _ := cfg.Get(hourlyLimitKey)
	timeout, _ := cfg.Get(timeoutKey)

	if limit.Value != 4000 || limit.Origin != (config.Origin{Layer: config.LayerUser, Source: userSource}) {
		t.Errorf("hourly_limit = %+v; want 4000 from user.toml", limit)
	}

	if timeout.Value != 90 || timeout.Origin.Layer != config.LayerRepository {
		t.Errorf("github_timeout = %+v; want 90 from repository", timeout)
	}
}

func TestNewRejectsBadInput(t *testing.T) {
	t.Parallel()

	repo := func(values map[string]any) config.Input {
		return config.Input{Layer: config.LayerRepository, Source: repositorySource, Values: values}
	}
	tests := []struct {
		name  string
		want  string
		input config.Input
	}{
		{
			name:  "string for int",
			want:  "cli.github_timeout (user user.toml): want an integer, got string",
			input: user(map[string]any{timeoutKey: "30"}),
		},
		{name: "float for int", want: "want an integer, got float64", input: user(map[string]any{timeoutKey: 1.5})},
		{
			name:  "int for string",
			want:  "analytics.password_file (user user.toml): want a string, got int",
			input: user(map[string]any{analyticsFileKey: 3}),
		},
		{
			name:  "below range",
			want:  "cli.github_timeout (user user.toml): 0 is outside 1 to 600",
			input: user(map[string]any{timeoutKey: 0}),
		},
		{
			name:  "above range",
			want:  "gh_budget.hourly_limit (user user.toml): 20000 is outside 0 to 15000",
			input: user(map[string]any{hourlyLimitKey: 20000}),
		},
		{
			name:  "unknown key",
			want:  "cli.nope (user user.toml): " + unknownKey,
			input: user(map[string]any{"cli.nope": 1}),
		},
		{
			name:  "secret in repository",
			want:  "analytics.password_file (repository repo.toml): not allowed in the committed repository layer",
			input: repo(map[string]any{"analytics": map[string]any{"password_file": "/s"}}),
		},
		{
			name:  "restricted in repository",
			want:  "gh_budget.hourly_limit (repository repo.toml): not allowed in the committed repository layer",
			input: repo(map[string]any{hourlyLimitKey: 10}),
		},
	}

	for _, testCase := range tests {
		t.Run(testCase.name, func(t *testing.T) {
			t.Parallel()

			_, err := config.New(testCase.input)
			if err == nil || !strings.Contains(err.Error(), testCase.want) {
				t.Errorf("New() error = %v; want it to contain %q", err, testCase.want)
			}
		})
	}
}

func TestNewReportsEveryFailingKey(t *testing.T) {
	t.Parallel()

	_, err := config.New(user(map[string]any{
		hourlyLimitKey: -1,
		timeoutKey:     -1,
	}))
	if err == nil {
		t.Fatal("New() error = nil; want both range errors")
	}

	for _, want := range []string{
		"gh_budget.hourly_limit (user user.toml): -1 is outside 0 to 15000",
		"cli.github_timeout (user user.toml): -1 is outside 1 to 600",
	} {
		if !strings.Contains(err.Error(), want) {
			t.Errorf("error %q lacks %q", err, want)
		}
	}
}

func TestNewAcceptsIndependentBudgetBounds(t *testing.T) {
	t.Parallel()

	cfg, err := config.New(
		user(map[string]any{hourlyLimitKey: 300}),
		config.Input{
			Layer:  config.LayerWorktree,
			Source: worktreeSource,
			Values: map[string]any{coreFloorKey: 1000},
		},
	)
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	wantLimitOrigin := config.Origin{Layer: config.LayerUser, Source: userSource}
	limit, limitOK := cfg.Get(hourlyLimitKey)

	if !limitOK || limit.Value != 300 || limit.Origin != wantLimitOrigin {
		t.Errorf("Get(%s) = %+v, %v; want 300 from %+v", hourlyLimitKey, limit, limitOK, wantLimitOrigin)
	}

	wantFloorOrigin := config.Origin{Layer: config.LayerWorktree, Source: worktreeSource}
	floor, floorOK := cfg.Get(coreFloorKey)

	if !floorOK || floor.Value != 1000 || floor.Origin != wantFloorOrigin {
		t.Errorf("Get(%s) = %+v, %v; want 1000 from %+v", coreFloorKey, floor, floorOK, wantFloorOrigin)
	}
}

func TestNewAcceptsZeroHourlyLimitWithPositiveCoreFloor(t *testing.T) {
	t.Parallel()

	cfg, err := config.New(user(map[string]any{hourlyLimitKey: 0, coreFloorKey: 1000}))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	limit, limitOK := cfg.Get(hourlyLimitKey)
	if !limitOK || limit.Value != 0 {
		t.Errorf("Get(%s) = %+v, %v; want 0", hourlyLimitKey, limit, limitOK)
	}

	floor, floorOK := cfg.Get(coreFloorKey)
	if !floorOK || floor.Value != 1000 {
		t.Errorf("Get(%s) = %+v, %v; want 1000", coreFloorKey, floor, floorOK)
	}
}

func TestNewOrdersLayersByPrecedence(t *testing.T) {
	t.Parallel()

	cfg, err := config.New(
		config.Input{
			Layer:  config.LayerFlags,
			Source: "flags",
			Values: map[string]any{timeoutKey: 15},
		},
		user(map[string]any{timeoutKey: 45}),
	)
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	got, _ := cfg.Get(timeoutKey)
	if got.Value != 15 || got.Origin.Layer != config.LayerFlags {
		t.Errorf("Get(%s) = %+v; want 15 from flags", timeoutKey, got)
	}
}

func TestSecretValueIsMaskedAndNeverInErrors(t *testing.T) {
	t.Parallel()

	cfg, err := config.New(user(map[string]any{analyticsFileKey: "/run/pw"}))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	got, _ := cfg.Get(analyticsFileKey)
	if got.Display() != maskedValue {
		t.Errorf("Display() = %q; want masked", got.Display())
	}

	_, err = config.New(config.Input{
		Layer: config.LayerRepository, Source: repositorySource,
		Values: map[string]any{analyticsFileKey: "/run/pw"},
	})
	if err == nil || strings.Contains(err.Error(), "/run/pw") {
		t.Errorf("error = %v; want a refusal without the value", err)
	}
}

func TestResolveDirs(t *testing.T) {
	t.Parallel()

	got := config.ResolveDirs("/home/a", map[string]string{"XDG_CONFIG_HOME": "/cfg", "XDG_STATE_HOME": "rel"})
	want := config.Dirs{
		Config: "/cfg",
		State:  filepath.Join("/home/a", ".local/state"),
		Cache:  filepath.Join("/home/a", ".cache"),
		Data:   filepath.Join("/home/a", ".local/share"),
	}

	if got != want {
		t.Errorf("ResolveDirs() = %+v; want %+v", got, want)
	}
}
