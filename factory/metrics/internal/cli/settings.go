// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"fmt"
	"strings"
	"time"

	"go.tbhb.dev/tbhbdev/factory/config"
	"go.tbhb.dev/tbhbdev/factory/config/load"
	"go.tbhb.dev/tbhbdev/factory/support/repofilter"

	sharedtelemetry "go.tbhb.dev/tbhbdev/factory/support/telemetry"

	"github.com/tbhb-dev/tbhbdev/factory/metrics/internal/adapters/telemetry"
	"github.com/tbhb-dev/tbhbdev/factory/metrics/internal/domain/reconcile"
)

const (
	// RepositoriesEnv names the setting that lists the repositories the service acts on.
	RepositoriesEnv = "TBHBDEV_GITHUB_METRICS_REPOSITORIES"
	listenEnv       = "LISTEN_ADDR"
	webhookFileEnv  = "WEBHOOK_SECRET_FILE"
	storeFileEnv    = "STORE_FILE"
	floorResetEnv   = "RECONCILE_FLOOR_RESET"
	backfillEnv     = "GITHUB_CI_BACKFILL"
	issueEpochEnv   = "ISSUE_METRICS_EPOCH"
	planEventsEnv   = "TBHBDEV_PLAN_METRICS_EVENTS"
	otlpEndpointEnv = "OTEL_EXPORTER_OTLP_ENDPOINT"
	defaultListen   = ":8080"
)

// setting registers one setting: its key, the environment variable that feeds it, the flag that overrides
// it, and its default.
type setting struct{ key, env, flag, def string }

// settingBindings registers every setting the service reads. The telemetry variables are the ones
// [sharedtelemetry.Resolve] reads.
func settingBindings() []setting {
	return []setting{
		{"github_metrics.listen", listenEnv, "", defaultListen},
		{"github_metrics.repositories", RepositoriesEnv, "repositories", ""},
		{"github_metrics.webhook_secret_file", webhookFileEnv, "", ""},
		{"github_metrics.store_file", storeFileEnv, "", ""},
		{"github_metrics.floor_reset", floorResetEnv, "", ""},
		{"github_metrics.app_id", appIDEnv, "", ""},
		{"github_metrics.installation_id", installationIDEnv, "", ""},
		{"github_metrics.app_key_file", appKeyFileEnv, "", ""},
		{"github_metrics.api_url", apiURLEnv, "", ""},
		{"github_metrics.ci_backfill", backfillEnv, "", ""},
		{"github_metrics.issue_epoch", issueEpochEnv, "", ""},
		{"github_metrics.plan_events", planEventsEnv, "", ""},
		{"github_metrics.otlp_endpoint", otlpEndpointEnv, "", ""},
		{"github_metrics.sdk_disabled", "OTEL_SDK_DISABLED", "", ""},
		{"github_metrics.telemetry_endpoint", "TBHB_TELEMETRY_ENDPOINT", "", ""},
		{"github_metrics.telemetry_allow_hosts", "TBHB_TELEMETRY_ALLOW_HOSTS", "", ""},
		{"github_metrics.claude_config_dir", "CLAUDE_CONFIG_DIR", "", ""},
	}
}

// Settings is every startup setting, read once and checked before the service listens.
type Settings struct {
	// IssueEpoch is the import time; issue metrics skip issues created before it. Zero counts all issues.
	IssueEpoch        time.Time
	Backfill          reconcile.CIConfig
	Scope             repofilter.Filter
	Listen            string
	WebhookSecretFile string
	StoreFile         string
	Metrics           telemetry.Settings
	Reconcile         reconcileConfig
	FloorReset        bool
	PlanEvents        bool
}

// LoadSettings reads the registered settings from the environment and the changed flags and checks them.
// The error names the invalid setting.
func LoadSettings(getenv func(string) string, flags map[string]any) (Settings, error) {
	get, err := readValues(getenv, flags)
	if err != nil {
		return Settings{}, err
	}

	return parseSettings(get)
}

// readValues merges the defaults, the registered environment variables and the changed flags, and returns a
// lookup of the merged text by environment variable name.
func readValues(getenv func(string) string, flags map[string]any) (func(string) string, error) {
	all := settingBindings()
	keys := make([]config.Key, 0, len(all))
	bindings := make([]config.Binding, 0, len(all))
	env := make(map[string]string, len(all))

	for _, item := range all {
		keys = append(keys, config.Key{
			Default: item.def, Name: item.key, Choices: nil, Kind: config.KindString,
			Min: 0, Max: 0, Secret: false, RepoSafe: false,
		})
		bindings = append(bindings, config.Binding{Parse: nil, Env: item.env, Flag: item.flag, Key: item.key})

		if value := getenv(item.env); value != "" {
			env[item.env] = value
		}
	}

	registry, err := config.NewRegistry(config.Module{Keys: keys, Env: bindings})
	if err != nil {
		return nil, fmt.Errorf("register settings: %w", err)
	}

	snapshot, err := load.Read(load.Options{
		Registry: &registry, Env: env, Flags: flags, Home: "", Root: "", GitDir: "", CommonDir: "",
		Replacement: "", SkipUser: true, Restricted: false,
	})
	if err != nil {
		return nil, fmt.Errorf("read settings: %w", err)
	}

	return func(name string) string {
		for _, item := range all {
			if item.env != name {
				continue
			}

			value, found := snapshot.Get(item.key)
			if text, isText := value.Value.(string); found && isText {
				return text
			}
		}

		return ""
	}, nil
}

func parseSettings(get func(string) string) (Settings, error) {
	scope, err := repofilter.Parse(get(RepositoriesEnv))
	if err != nil {
		return Settings{}, fmt.Errorf("configure --repositories or %s: %w", RepositoriesEnv, err)
	}

	var metrics telemetry.Settings

	if strings.TrimSpace(get(otlpEndpointEnv)) != "" {
		options := sharedtelemetry.Options{Getenv: get, HomeDir: nil, ManagedPath: ""}

		resolved, resolveErr := sharedtelemetry.Resolve(options)
		if resolveErr != nil {
			return Settings{}, fmt.Errorf("resolve telemetry: %w", resolveErr)
		}

		metrics = telemetry.Settings{Endpoint: resolved.Endpoint, Enabled: !resolved.Disabled && resolved.Allowed}
	}

	cfg, err := reconcilerConfig(get)
	if err != nil {
		return Settings{}, err
	}

	backfill, err := ciBackfillConfig(get)
	if err != nil {
		return Settings{}, err
	}

	backfill.Scope = scope

	epoch, err := issueEpoch(get(issueEpochEnv))
	if err != nil {
		return Settings{}, err
	}

	return Settings{
		Scope:             scope,
		Metrics:           metrics,
		Backfill:          backfill,
		Reconcile:         cfg,
		Listen:            get(listenEnv),
		WebhookSecretFile: get(webhookFileEnv),
		StoreFile:         get(storeFileEnv),
		FloorReset:        get(floorResetEnv) == "1",
		IssueEpoch:        epoch,
		PlanEvents:        get(planEventsEnv) == "1",
	}, nil
}

// issueEpoch parses the import epoch. An empty value means no epoch.
func issueEpoch(value string) (time.Time, error) {
	if value == "" {
		return time.Time{}, nil
	}

	epoch, err := time.Parse(time.RFC3339, value)
	if err != nil {
		return time.Time{}, fmt.Errorf("configure %s as an RFC 3339 time: %w", issueEpochEnv, err)
	}

	return epoch, nil
}
