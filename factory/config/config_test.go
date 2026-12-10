// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package config_test

import (
	"os"
	"path/filepath"
	"slices"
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
	connectKey       = "connect.endpoints"
	analyticsPortKey = "analytics.port"
	loaderEnabledKey = "analytics.loader_enabled"
	opAccountValue   = "example.1password.com"
	connectURL       = "https://connect.example.com"
	analyticsDBName  = "analytics"
	maskedValue      = "********"
	unknownKey       = "unknown key"
)

func user(values map[string]any) config.Input {
	return layerInput(config.LayerUser, values)
}

func layerInput(layer config.Layer, values map[string]any) config.Input {
	source := userSource
	if layer == config.LayerRepository {
		source = repositorySource
	}

	return config.Input{Layer: layer, Source: source, Values: values}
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

	wantScalars := map[string]any{
		"op.account":                      "",
		"admin.vault":                     "",
		"admin.item":                      "",
		"analytics.host":                  "localhost",
		"analytics.port":                  5432,
		"analytics.database":              analyticsDBName,
		"analytics.user":                  "analytics_owner",
		"analytics.password_file":         "",
		"analytics.reader_password_file":  "",
		"analytics.grafana_password_file": "",
		"analytics.loader_password_file":  "",
		"analytics.owner_role":            "analytics_owner",
		"analytics.loader_role":           "analytics_loader",
		"analytics.reader_role":           "analytics_reader",
		"analytics.grafana_role":          "grafana_reader",
		"analytics.loader_enabled":        false,
	}

	assertDefaultScalars(t, cfg, wantScalars)

	for _, key := range []string{connectKey, "admin.protected_repositories"} {
		gotValue, found := cfg.Get(key)
		gotSlice, isSlice := gotValue.Value.([]string)

		if !found || !isSlice || len(gotSlice) != 0 || gotValue.Origin.Layer != config.LayerDefaults {
			t.Errorf("Get(%s) = %+v, %v; want empty []string default", key, gotValue, found)
		}
	}
}

func assertDefaultScalars(t *testing.T, cfg config.Config, wantScalars map[string]any) {
	t.Helper()

	for key, want := range wantScalars {
		gotValue, found := cfg.Get(key)
		if !found || gotValue.Value != want || gotValue.Origin.Layer != config.LayerDefaults {
			t.Errorf("Get(%s) = %+v, %v; want default %v", key, gotValue, found, want)
		}
	}
}

func TestNewMergesNestedValuesAndKeepsOrigins(t *testing.T) {
	t.Parallel()

	cfg, err := config.New(
		layerInput(config.LayerUser, map[string]any{"gh_budget": map[string]any{"hourly_limit": int64(4000)}}),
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

func TestNewRegistersOperatorConnectAdminAndAnalytics(t *testing.T) {
	t.Parallel()

	cfg, err := config.New(layerInput(config.LayerUser, map[string]any{
		"op": map[string]any{"account": opAccountValue},
		"connect": map[string]any{
			"endpoints": []any{"https://connect-1.example.com", "https://connect-2.example.com"},
		},
		"admin": map[string]any{
			"vault":                  "vault-admin",
			"item":                   "item-admin",
			"protected_repositories": []string{},
		},
		"analytics": map[string]any{
			"host":           "db.example.com",
			"port":           5433,
			"loader_enabled": true,
		},
	}))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	account, _ := cfg.Get("op.account")
	if account.Value != opAccountValue {
		t.Errorf("op.account = %+v; want %s", account, opAccountValue)
	}

	endpoints, _ := cfg.Get(connectKey)
	gotEndpoints, hasEndpoints := endpoints.Value.([]string)
	wantEndpoints := []string{"https://connect-1.example.com", "https://connect-2.example.com"}

	if !hasEndpoints || !slices.Equal(gotEndpoints, wantEndpoints) {
		t.Errorf("connect.endpoints = %v; want %v", gotEndpoints, wantEndpoints)
	}

	protected, _ := cfg.Get("admin.protected_repositories")
	gotProtected, ok := protected.Value.([]string)

	if !ok || len(gotProtected) != 0 {
		t.Errorf("admin.protected_repositories = %+v; want empty slice", protected)
	}

	port, _ := cfg.Get(analyticsPortKey)
	if port.Value != 5433 {
		t.Errorf("analytics.port = %+v; want 5433", port)
	}

	loaderEnabled, _ := cfg.Get(loaderEnabledKey)
	if loaderEnabled.Value != true {
		t.Errorf("analytics.loader_enabled = %+v; want true", loaderEnabled)
	}
}

type badInputCase struct {
	name  string
	want  string
	input config.Input
}

func assertBadInput(t *testing.T, tests []badInputCase) {
	t.Helper()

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

func TestNewRejectsBadInput(t *testing.T) {
	t.Parallel()

	tests := []badInputCase{
		{
			name:  "string for int",
			want:  "cli.github_timeout (user user.toml): want an integer, got string",
			input: layerInput(config.LayerUser, map[string]any{timeoutKey: "30"}),
		},
		{
			name:  "float for int",
			want:  "want an integer, got float64",
			input: layerInput(config.LayerUser, map[string]any{timeoutKey: 1.5}),
		},
		{
			name:  "int for string",
			want:  "analytics.password_file (user user.toml): want a string, got int",
			input: layerInput(config.LayerUser, map[string]any{analyticsFileKey: 3}),
		},
		{
			name:  "below range",
			want:  "cli.github_timeout (user user.toml): 0 is outside 1 to 600",
			input: layerInput(config.LayerUser, map[string]any{timeoutKey: 0}),
		},
		{
			name:  "above range",
			want:  "gh_budget.hourly_limit (user user.toml): 20000 is outside 0 to 15000",
			input: layerInput(config.LayerUser, map[string]any{hourlyLimitKey: 20000}),
		},
		{
			name:  "unknown key",
			want:  "cli.nope (user user.toml): unknown key",
			input: layerInput(config.LayerUser, map[string]any{"cli.nope": 1}),
		},
		{
			name: "secret in repository",
			want: "analytics.password_file (repository repo.toml): not allowed in the committed repository layer",
			input: layerInput(config.LayerRepository, map[string]any{
				"analytics": map[string]any{"password_file": "/s"},
			}),
		},
		{
			name:  "restricted in repository",
			want:  "gh_budget.hourly_limit (repository repo.toml): not allowed in the committed repository layer",
			input: layerInput(config.LayerRepository, map[string]any{hourlyLimitKey: 10}),
		},
	}

	assertBadInput(t, tests)
}

func TestNewRejectsBadLegacyInput(t *testing.T) {
	t.Parallel()

	tests := []badInputCase{
		{
			name:  "int for bool",
			want:  "analytics.loader_enabled (user user.toml): want a boolean, got int",
			input: layerInput(config.LayerUser, map[string]any{loaderEnabledKey: 1}),
		},
		{
			name:  "string for strings",
			want:  "connect.endpoints (user user.toml): want a list of strings, got string",
			input: layerInput(config.LayerUser, map[string]any{connectKey: connectURL}),
		},
		{
			name:  "non-string element in strings",
			want:  "connect.endpoints (user user.toml): want a list of strings, got []interface {}",
			input: layerInput(config.LayerUser, map[string]any{connectKey: []any{connectURL, 1}}),
		},
		{
			name:  "empty connect endpoints",
			want:  "connect.endpoints (user user.toml): must not be empty",
			input: layerInput(config.LayerUser, map[string]any{connectKey: []string{}}),
		},
		{
			name:  "empty string in strings",
			want:  "admin.protected_repositories (user user.toml): contains an empty string",
			input: layerInput(config.LayerUser, map[string]any{"admin.protected_repositories": []string{""}}),
		},
		{
			name:  "port below range",
			want:  "analytics.port (user user.toml): 0 is outside 1 to 65535",
			input: layerInput(config.LayerUser, map[string]any{analyticsPortKey: 0}),
		},
		{
			name:  "port above range",
			want:  "analytics.port (user user.toml): 65536 is outside 1 to 65535",
			input: layerInput(config.LayerUser, map[string]any{analyticsPortKey: 65536}),
		},
		{
			name:  "op in repository",
			want:  "op.account (repository repo.toml): not allowed in the committed repository layer",
			input: layerInput(config.LayerRepository, map[string]any{"op.account": opAccountValue}),
		},
		{
			name:  "connect in repository",
			want:  "connect.endpoints (repository repo.toml): not allowed in the committed repository layer",
			input: layerInput(config.LayerRepository, map[string]any{connectKey: []string{connectURL}}),
		},
		{
			name:  "admin in repository",
			want:  "admin.vault (repository repo.toml): not allowed in the committed repository layer",
			input: layerInput(config.LayerRepository, map[string]any{"admin.vault": "vault-admin"}),
		},
		{
			name:  "analytics in repository",
			want:  "analytics.host (repository repo.toml): not allowed in the committed repository layer",
			input: layerInput(config.LayerRepository, map[string]any{"analytics.host": "localhost"}),
		},
	}

	assertBadInput(t, tests)
}

func TestNewReportsEveryFailingKey(t *testing.T) {
	t.Parallel()

	_, err := config.New(layerInput(config.LayerUser, map[string]any{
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
		layerInput(config.LayerUser, map[string]any{hourlyLimitKey: 300}),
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

	cfg, err := config.New(layerInput(config.LayerUser, map[string]any{hourlyLimitKey: 0, coreFloorKey: 1000}))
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
		layerInput(config.LayerUser, map[string]any{timeoutKey: 45}),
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

	secretKeys := []string{
		analyticsFileKey,
		"analytics.reader_password_file",
		"analytics.grafana_password_file",
		"analytics.loader_password_file",
	}

	for _, key := range secretKeys {
		cfg, err := config.New(layerInput(config.LayerUser, map[string]any{key: "/run/pw"}))
		if err != nil {
			t.Fatalf("New(%s) error = %v", key, err)
		}

		got, _ := cfg.Get(key)
		if got.Display() != "********" {
			t.Errorf("%s Display() = %q; want masked", key, got.Display())
		}

		_, err = config.New(config.Input{
			Layer:  config.LayerRepository,
			Source: repositorySource,
			Values: map[string]any{key: "/run/pw"},
		})
		if err == nil || strings.Contains(err.Error(), "/run/pw") {
			t.Errorf("%s error = %v; want a refusal without the value", key, err)
		}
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

func testKey(name string, kind config.Kind, def any, secret bool) config.Key {
	return config.Key{
		Name: name, Kind: kind, Default: def, Choices: nil, Min: 0, Max: 0, Secret: secret, RepoSafe: false,
	}
}

func billing() config.Module {
	return config.Module{
		Keys: []config.Key{
			testKey("billing.url", config.KindString, "https://billing.example.com", false),
			testKey("billing.token_file", config.KindString, nil, true),
		},
		Env: []config.Binding{{Env: "BILLING_URL", Flag: "", Key: "billing.url", Parse: nil}},
	}
}

func TestRegistryRefusesDuplicatesAndUnboundKeys(t *testing.T) {
	t.Parallel()

	duplicate := config.Module{Keys: []config.Key{testKey(timeoutKey, config.KindInt, 1, false)}, Env: nil}

	_, err := config.Default().Extend(duplicate)
	if err == nil || !strings.Contains(err.Error(), timeoutKey) {
		t.Errorf("duplicate key error = %v; want one naming %s", err, timeoutKey)
	}

	unbound := config.Module{Keys: nil, Env: []config.Binding{{Env: "LONELY", Flag: "", Key: "lonely.key", Parse: nil}}}

	_, err = config.NewRegistry(unbound)
	if err == nil || !strings.Contains(err.Error(), "LONELY") {
		t.Errorf("unbound binding error = %v; want one naming LONELY", err)
	}
}

func TestRegisteredModuleKeysValidate(t *testing.T) {
	t.Parallel()

	registry, err := config.NewRegistry(billing())
	if err != nil {
		t.Fatalf("NewRegistry() error = %v", err)
	}

	cfg, err := registry.New(user(map[string]any{"billing": map[string]any{"url": "https://other.example.com"}}))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	if got, _ := cfg.Get("billing.url"); got.Value != "https://other.example.com" {
		t.Errorf("billing.url = %v", got.Value)
	}

	if _, found := cfg.Get(timeoutKey); found {
		t.Errorf("a registry of one module declares %s of another", timeoutKey)
	}

	_, err = registry.New(user(map[string]any{timeoutKey: 5}))
	if err == nil || !strings.Contains(err.Error(), unknownKey) {
		t.Errorf("New() error = %v; want %s", err, unknownKey)
	}
}

func secretConfig(t *testing.T, path string) config.Config {
	t.Helper()

	registry, err := config.NewRegistry(billing())
	if err != nil {
		t.Fatalf("NewRegistry() error = %v", err)
	}

	cfg, err := registry.New(user(map[string]any{"billing.token_file": path}))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	return cfg
}

func TestReadSecretReturnsTrimmedContentAndMasksPath(t *testing.T) {
	t.Parallel()

	token := filepath.Join(t.TempDir(), "token")

	err := os.WriteFile(token, []byte("hunter2\n"), 0o600)
	if err != nil {
		t.Fatal(err)
	}

	cfg := secretConfig(t, token)

	secret, err := cfg.ReadSecret("billing.token_file")
	if err != nil || secret != "hunter2" {
		t.Errorf("ReadSecret() = %q, %v; want hunter2", secret, err)
	}

	if got, _ := cfg.Get("billing.token_file"); got.Display() != maskedValue {
		t.Errorf("Display() = %q; want it masked", got.Display())
	}

	_, err = cfg.ReadSecret("billing.url")
	if err == nil {
		t.Error("ReadSecret() read a key that is not secret")
	}
}

func TestReadSecretKeepsPathAndContentOutOfErrors(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	empty := filepath.Join(dir, "empty")

	err := os.WriteFile(empty, []byte("\n"), 0o600)
	if err != nil {
		t.Fatal(err)
	}

	for _, path := range []string{empty, filepath.Join(dir, "missing"), dir} {
		_, readErr := secretConfig(t, path).ReadSecret("billing.token_file")
		if readErr == nil {
			t.Errorf("ReadSecret(%s) succeeded", path)

			continue
		}

		if text := readErr.Error(); strings.Contains(text, path) {
			t.Errorf("error %q leaks the secret file path", text)
		}
	}
}
