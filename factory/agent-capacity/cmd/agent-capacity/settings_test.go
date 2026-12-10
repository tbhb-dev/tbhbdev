// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"context"
	"flag"
	"io"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
	"go.tbhb.dev/tbhbdev/factory/config"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/capacity"
)

func lookupFrom(env map[string]string) func(string) (string, bool) {
	return func(name string) (string, bool) {
		value, found := env[name]

		return value, found
	}
}

func TestReadSettingsFromEnvironment(t *testing.T) {
	t.Parallel()

	got, err := readSettings(lookupFrom(map[string]string{
		"OTEL_EXPORTER_OTLP_PROTOCOL":         "grpc",
		"OTEL_EXPORTER_OTLP_LOGS_PROTOCOL":    httpProtocol,
		"PATH":                                "/bin",
		"AGENT_CAPACITY_SPOOL_DIR":            "/spool",
		"CODEX_HOME":                          "/codex",
		"AGENT_CAPACITY_CLAUDE_TRANSCRIPTS":   "/transcripts",
		"OTEL_EXPORTER_OTLP_UNREGISTERED_KEY": "ignored",
	}), nil)
	require.NoError(t, err)

	assert.Equal(t, "grpc", got.metrics.Protocol, "the general protocol is the fallback")
	assert.Equal(t, httpProtocol, got.logs.Protocol, "the specific protocol wins")
	assert.Equal(t, "/bin", got.path)
	assert.Equal(t, "/spool", got.spoolDir)
	assert.Equal(t, "/codex", got.codexHome)
	assert.Equal(t, "/transcripts", got.claudeTranscripts)
}

func TestSharedEndpointYieldsToConfiguredEndpoints(t *testing.T) {
	t.Parallel()

	const shared = "http://shared.example"

	unset, err := readSettings(lookupFrom(nil), nil)
	require.NoError(t, err)

	unset = unset.withSharedEndpoint(shared)
	assert.Equal(t, shared, unset.metrics.Endpoint)
	assert.Equal(t, shared, unset.logs.Endpoint)

	general, err := readSettings(lookupFrom(map[string]string{"OTEL_EXPORTER_OTLP_ENDPOINT": "http://general"}), nil)
	require.NoError(t, err)

	general = general.withSharedEndpoint(shared)
	assert.Empty(t, general.metrics.Endpoint)
	assert.Empty(t, general.logs.Endpoint)

	specific, err := readSettings(lookupFrom(map[string]string{"OTEL_EXPORTER_OTLP_LOGS_ENDPOINT": "http://logs"}), nil)
	require.NoError(t, err)

	specific = specific.withSharedEndpoint(shared)
	assert.Equal(t, shared, specific.metrics.Endpoint)
	assert.Empty(t, specific.logs.Endpoint)
}

func TestReadSettingsFlagOverridesEnvironment(t *testing.T) {
	t.Parallel()

	flags := flag.NewFlagSet("sample", flag.ContinueOnError)
	flags.String(flagSpoolDir, "", "")
	flags.String(flagCodexHome, "", "")
	require.NoError(t, flags.Parse([]string{"--spool-dir=/flag"}))

	got, err := readSettings(lookupFrom(map[string]string{
		"AGENT_CAPACITY_SPOOL_DIR": "/env", "CODEX_HOME": "/codex",
	}), flags)
	require.NoError(t, err)

	assert.Equal(t, "/flag", got.spoolDir)
	assert.Equal(t, "/codex", got.codexHome, "an unset flag leaves the environment value")
}

func TestReadSettingsDefaultsAreEmpty(t *testing.T) {
	t.Parallel()

	got, err := readSettings(lookupFrom(nil), nil)
	require.NoError(t, err)
	assert.Zero(t, got)
}

func TestReadModuleRefusesAKeyTheSharedRegistryOwns(t *testing.T) {
	t.Parallel()

	own := config.Module{Keys: []config.Key{textKey("cli.github_timeout")}, Env: nil}

	_, err := readModule(own, lookupFrom(nil), nil)
	require.ErrorContains(t, err, "cli.github_timeout")
}

// The test sets the environment, so it can't run in parallel.
func TestInvalidProtocolFailsEveryCommandThatReadsSettings(t *testing.T) {
	t.Setenv("OTEL_EXPORTER_OTLP_LOGS_PROTOCOL", "unknown")

	_, err := readSettings(os.LookupEnv, nil)
	require.ErrorContains(t, err, keyLogsProtocol)

	_, err = parseServe([]string{serveCommand})
	require.ErrorIs(t, err, errArguments)

	_, err = parseProbe([]string{claudeFlag, workFlag})
	require.ErrorIs(t, err, capacity.ErrInvalidReading)

	err = capture([]string{claudeFlag, workFlag}, strings.NewReader(emptyLimits), time.Now())
	require.ErrorIs(t, err, capacity.ErrInvalidReading)

	var diagnostic strings.Builder

	assert.Equal(
		t,
		argumentExit,
		loginCommand(context.Background(), loginFixture(t, true), nil, io.Discard, &diagnostic),
	)
	assert.Equal(t, loginRefused, diagnostic.String())

	args := []string{runSubcommand, instanceFlag, aliasFileFlag, aliasRootFlag}
	assert.Equal(t, argumentExit, sessionCommand(context.Background(), args, io.Discard))
}
