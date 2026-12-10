// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"cmp"
	"flag"
	"fmt"

	"go.tbhb.dev/tbhbdev/factory/config"
	"go.tbhb.dev/tbhbdev/factory/config/load"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/export"
)

const (
	keyGeneralProtocol    = "agent_capacity.otlp.protocol"
	keyMetricsProtocol    = "agent_capacity.otlp.metrics_protocol"
	keyLogsProtocol       = "agent_capacity.otlp.logs_protocol"
	keyGeneralEndpoint    = "agent_capacity.otlp.endpoint"
	keyMetricsEndpoint    = "agent_capacity.otlp.metrics_endpoint"
	keyLogsEndpoint       = "agent_capacity.otlp.logs_endpoint"
	keyPath               = "agent_capacity.path"
	keySpoolDir           = "agent_capacity.spool_dir"
	keyCodexHome          = "agent_capacity.codex_home"
	keyClaudeTranscripts  = "agent_capacity.claude_transcripts"
	flagSpoolDir          = "spool-dir"
	flagCodexHome         = "codex-home"
	flagClaudeTranscripts = "claude-transcripts"
)

// settings holds every value the command takes from the environment or a flag. The wiring reads them once,
// through the registered loader, so no package under internal reads the environment.
type settings struct {
	path              string
	spoolDir          string
	codexHome         string
	claudeTranscripts string
	metrics           export.Options
	logs              export.Options
}

func textKey(name string, choices ...string) config.Key {
	return config.Key{
		Name: name, Kind: config.KindString, Default: "", Choices: choices, Min: 0, Max: 0, Secret: false,
		RepoSafe: false,
	}
}

// protocolKey accepts the two transports the export package supports, and no protocol for its default.
func protocolKey(name string) config.Key {
	return textKey(name, "", "grpc", "http/protobuf")
}

func module() config.Module {
	return config.Module{
		Keys: []config.Key{
			protocolKey(keyGeneralProtocol),
			protocolKey(keyMetricsProtocol),
			protocolKey(keyLogsProtocol),
			textKey(
				keyGeneralEndpoint,
			),
			textKey(keyMetricsEndpoint),
			textKey(keyLogsEndpoint),
			textKey(keyPath),
			textKey(keySpoolDir),
			textKey(keyCodexHome),
			textKey(keyClaudeTranscripts),
		},
		Env: []config.Binding{
			{Env: "OTEL_EXPORTER_OTLP_PROTOCOL", Key: keyGeneralProtocol, Flag: "", Parse: nil},
			{Env: "OTEL_EXPORTER_OTLP_METRICS_PROTOCOL", Key: keyMetricsProtocol, Flag: "", Parse: nil},
			{Env: "OTEL_EXPORTER_OTLP_LOGS_PROTOCOL", Key: keyLogsProtocol, Flag: "", Parse: nil},
			{Env: "OTEL_EXPORTER_OTLP_ENDPOINT", Key: keyGeneralEndpoint, Flag: "", Parse: nil},
			{Env: "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT", Key: keyMetricsEndpoint, Flag: "", Parse: nil},
			{Env: "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT", Key: keyLogsEndpoint, Flag: "", Parse: nil},
			{Env: "PATH", Key: keyPath, Flag: "", Parse: nil},
			{Env: "AGENT_CAPACITY_SPOOL_DIR", Key: keySpoolDir, Flag: flagSpoolDir, Parse: nil},
			{Env: "CODEX_HOME", Key: keyCodexHome, Flag: flagCodexHome, Parse: nil},
			{
				Env: "AGENT_CAPACITY_CLAUDE_TRANSCRIPTS", Key: keyClaudeTranscripts, Flag: flagClaudeTranscripts,
				Parse: nil,
			},
		},
	}
}

// readSettings resolves the settings from the environment, then from the flags the command line set.
// A flag set may be nil. A protocol outside the supported transports fails with an error that names its setting.
func readSettings(lookup func(string) (string, bool), flags *flag.FlagSet) (settings, error) {
	snapshot, err := readModule(module(), lookup, flags)
	if err != nil {
		return settings{}, err
	}

	text := func(key string) string {
		value, _ := snapshot.Get(key)

		return fmt.Sprint(value.Value)
	}
	options := func(protocol, endpoint string) export.Options {
		return export.Options{
			Protocol:       cmp.Or(text(protocol), text(keyGeneralProtocol)),
			SharedEndpoint: "",
			EndpointSet:    cmp.Or(text(endpoint), text(keyGeneralEndpoint)) != "",
		}
	}

	return settings{
		metrics: options(keyMetricsProtocol, keyMetricsEndpoint), logs: options(keyLogsProtocol, keyLogsEndpoint),
		path: text(keyPath), spoolDir: text(keySpoolDir), codexHome: text(keyCodexHome),
		claudeTranscripts: text(keyClaudeTranscripts),
	}, nil
}

// readModule registers the module with the shared keys and loads its keys. The loader reads no file.
func readModule(own config.Module, lookup func(string) (string, bool), flags *flag.FlagSet) (config.Config, error) {
	registry, err := config.Default().Extend(own)
	if err != nil {
		return config.Config{}, fmt.Errorf("register settings: %w", err)
	}

	env := make(map[string]string)

	for _, binding := range own.Env {
		if value, found := lookup(binding.Env); found {
			env[binding.Env] = value
		}
	}

	changed := make(map[string]any)

	if flags != nil {
		flags.Visit(func(set *flag.Flag) { changed[set.Name] = set.Value.String() })
	}

	snapshot, err := load.Read(load.Options{
		Registry: &registry, Env: env, Flags: changed, SkipUser: true,
		Home: "", Root: "", GitDir: "", CommonDir: "", Replacement: "", Restricted: false,
	})
	if err != nil {
		return config.Config{}, fmt.Errorf("read settings: %w", err)
	}

	return snapshot, nil
}
