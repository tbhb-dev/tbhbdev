// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"context"
	"flag"
	"io"
	"log/slog"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
	"go.tbhb.dev/tbhbdev/factory/config"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/capacity"
)

const (
	grpcProtocol       = "grpc"
	envGeneralProtocol = "OTEL_EXPORTER_OTLP_PROTOCOL"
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
		envGeneralProtocol:                    grpcProtocol,
		"OTEL_EXPORTER_OTLP_LOGS_PROTOCOL":    httpProtocol,
		"PATH":                                "/bin",
		"AGENT_CAPACITY_SPOOL_DIR":            "/spool",
		"CODEX_HOME":                          "/codex",
		"AGENT_CAPACITY_CLAUDE_TRANSCRIPTS":   "/transcripts",
		"OTEL_EXPORTER_OTLP_UNREGISTERED_KEY": "ignored",
	}), nil)
	require.NoError(t, err)

	assert.Equal(t, grpcProtocol, got.metrics.Protocol, "the general protocol is the fallback")
	assert.Equal(t, httpProtocol, got.logs.Protocol, "the specific protocol wins")
	assert.Equal(t, "/bin", got.path)
	assert.Equal(t, "/spool", got.spoolDir)
	assert.Equal(t, "/codex", got.codexHome)
	assert.Equal(t, "/transcripts", got.claudeTranscripts)
}

func TestProtocolSourcesForLogsAndMetrics(t *testing.T) {
	t.Parallel()

	for _, testCase := range []struct {
		name                  string
		env                   map[string]string
		wantMetrics, wantLogs string
	}{
		{"default", nil, "", ""},
		{"generic", map[string]string{envGeneralProtocol: grpcProtocol}, grpcProtocol, grpcProtocol},
		{"signal", map[string]string{
			envGeneralProtocol:                    grpcProtocol,
			"OTEL_EXPORTER_OTLP_METRICS_PROTOCOL": httpProtocol,
			"OTEL_EXPORTER_OTLP_LOGS_PROTOCOL":    httpProtocol,
		}, httpProtocol, httpProtocol},
	} {
		got, err := readSettings(lookupFrom(testCase.env), nil)
		require.NoError(t, err, testCase.name)

		assert.Equal(t, testCase.wantMetrics, got.metrics.Protocol, testCase.name)
		assert.Equal(t, testCase.wantLogs, got.logs.Protocol, testCase.name)
	}
}

func TestSharedEndpointYieldsToConfiguredEndpoints(t *testing.T) {
	t.Parallel()

	const shared = "http://shared.example"

	for _, testCase := range []struct {
		name                  string
		env                   map[string]string
		wantMetrics, wantLogs string
	}{
		{"unset", nil, shared, shared},
		{"general", map[string]string{"OTEL_EXPORTER_OTLP_ENDPOINT": "http://general"}, "", ""},
		{"specific", map[string]string{"OTEL_EXPORTER_OTLP_LOGS_ENDPOINT": "http://logs"}, shared, ""},
	} {
		got, err := readSettings(lookupFrom(testCase.env), nil)
		require.NoError(t, err, testCase.name)

		got = got.withSharedEndpoint(shared)
		assert.Equal(t, testCase.wantMetrics, got.metrics.Endpoint, testCase.name)
		assert.Equal(t, testCase.wantLogs, got.logs.Endpoint, testCase.name)
	}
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

	_, err = parseServe([]string{serveCommand}, nil)
	require.ErrorIs(t, err, errArguments)

	_, err = parseProbe([]string{claudeFlag, workFlag}, nil)
	require.ErrorIs(t, err, capacity.ErrInvalidReading)

	err = capture([]string{claudeFlag, workFlag}, strings.NewReader(emptyLimits), time.Now(), nil)
	require.ErrorIs(t, err, capacity.ErrInvalidReading)

	var diagnostic strings.Builder

	assert.Equal(
		t,
		argumentExit,
		loginCommand(context.Background(), loginFixture(t, true), nil, io.Discard, &diagnostic),
	)
	assert.Equal(t, loginRefused, diagnostic.String())

	args := []string{runSubcommand, instanceFlag, aliasFileFlag, aliasRootFlag}
	assert.Equal(t, argumentExit, sessionCommand(context.Background(), args, io.Discard, slog.New(slog.DiscardHandler)))
}
