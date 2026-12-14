// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"maps"
	"strings"
	"testing"
	"time"
)

func settingsFrom(env map[string]string, flags map[string]any) (Settings, error) {
	return LoadSettings(func(name string) string { return env[name] }, flags)
}

func TestLoadSettingsDefaults(t *testing.T) {
	t.Parallel()

	settings, err := settingsFrom(map[string]string{RepositoriesEnv: "example/*", storeFileEnv: "store.db"}, nil)
	if err != nil {
		t.Fatal(err)
	}

	if settings.Listen != ":8080" || settings.StoreFile != "store.db" || settings.FloorReset || settings.PlanEvents {
		t.Errorf("settings = %+v, want the default listen address, the store file and no floor reset", settings)
	}
}

func TestLoadSettingsFlagOverridesEnvironment(t *testing.T) {
	t.Parallel()

	env := map[string]string{RepositoriesEnv: "example/a", listenEnv: "127.0.0.1:9000", floorResetEnv: "1"}

	settings, err := settingsFrom(env, map[string]any{"repositories": "example/b"})
	if err != nil {
		t.Fatal(err)
	}

	if !settings.Scope.Allows("example/b") || settings.Scope.Allows("example/a") {
		t.Error("the --repositories flag must override the environment list")
	}

	if settings.Listen != "127.0.0.1:9000" || !settings.FloorReset {
		t.Errorf("settings = %+v, want the environment listen address and a floor reset", settings)
	}
}

func TestLoadSettingsNamesTheInvalidSetting(t *testing.T) {
	t.Parallel()

	for _, test := range []struct {
		name string
		env  map[string]string
		want string
	}{
		{"empty list", map[string]string{}, RepositoriesEnv},
		{"bad list", map[string]string{RepositoriesEnv: "example"}, RepositoriesEnv},
		{"trailing comma", map[string]string{RepositoriesEnv: "example/a,"}, RepositoriesEnv},
		{"bad pattern", map[string]string{RepositoriesEnv: "example/?"}, RepositoriesEnv},
		{"bad app id", map[string]string{
			RepositoriesEnv: allRepositories, appIDEnv: "0", installationIDEnv: "1", appKeyFileEnv: "k",
		}, appIDEnv},
		{"bad issue epoch", map[string]string{RepositoriesEnv: allRepositories, issueEpochEnv: "yesterday"}, issueEpochEnv},
		{"bad backfill", map[string]string{RepositoriesEnv: allRepositories, backfillEnv: "x"}, backfillEnv},
	} {
		_, err := settingsFrom(test.env, nil)
		if err == nil || !strings.Contains(err.Error(), test.want) {
			t.Errorf("%s: error = %v, want it to name %s", test.name, err, test.want)
		}
	}
}

func TestLoadSettingsIssueEpoch(t *testing.T) {
	t.Parallel()

	settings, err := settingsFrom(map[string]string{
		RepositoriesEnv: allRepositories, issueEpochEnv: "2026-12-20T00:00:00Z",
		planEventsEnv: "1",
	}, nil)
	if err != nil {
		t.Fatal(err)
	}

	if want := time.Date(2026, 12, 20, 0, 0, 0, 0, time.UTC); !settings.IssueEpoch.Equal(want) {
		t.Errorf("issue epoch = %v, want %v", settings.IssueEpoch, want)
	}

	if !settings.PlanEvents {
		t.Error("Plan metrics must be enabled by the environment")
	}
}

func TestLoadSettingsTelemetryOptIn(t *testing.T) {
	t.Parallel()

	base := map[string]string{RepositoriesEnv: allRepositories, "TBHB_TELEMETRY_ALLOW_HOSTS": "192.0.2.2"}

	for _, test := range []struct {
		name, endpoint, fallback string
		want                     bool
	}{
		{"unset", "", "", false},
		{"fallback only", "", "http://192.0.2.2:4318", false},
		{"explicit endpoint", " http://192.0.2.2:4318 ", "", true},
		{"blocked host", "http://192.0.2.1:4318", "", false},
	} {
		env := map[string]string{otlpEndpointEnv: test.endpoint, "TBHB_TELEMETRY_ENDPOINT": test.fallback}

		maps.Copy(env, base)

		settings, err := settingsFrom(env, nil)
		if err != nil || settings.Metrics.Enabled != test.want {
			t.Errorf("%s: enabled = %t, error = %v, want %t", test.name, settings.Metrics.Enabled, err, test.want)
		}
	}
}
