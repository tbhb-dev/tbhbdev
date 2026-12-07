// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package telemetry_test

import (
	"os"
	"path/filepath"
	"strings"
	"syscall"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/telemetry"
)

const (
	endpointEnv = "OTEL_EXPORTER_OTLP_ENDPOINT"
	fallbackEnv = "TBHB_TELEMETRY_ENDPOINT"
	allowEnv    = "TBHB_TELEMETRY_ALLOW_HOSTS"
	disabledEnv = "OTEL_SDK_DISABLED"
	userFile    = "settings.json"

	managedEndpoint = "https://managed.example"
	userEndpoint    = "https://user.example"
	localEndpoint   = "http://localhost:4318"
	settingsLimit   = 64 * 1024
)

func TestDiscoverPrecedence(t *testing.T) {
	t.Parallel()

	managed := filepath.Join(t.TempDir(), "managed-settings.json")
	home := t.TempDir()
	configDir := filepath.Join(home, ".claude")

	err := os.Mkdir(configDir, 0o700)
	if err != nil {
		t.Fatal(err)
	}

	writeSettings(t, managed, `{"env":{"OTEL_EXPORTER_OTLP_ENDPOINT":"https://managed.example"}}`)
	writeSettings(
		t,
		filepath.Join(configDir, userFile),
		`{"env":{"OTEL_EXPORTER_OTLP_ENDPOINT":"https://user.example",`+
			`"TBHB_TELEMETRY_ALLOW_HOSTS":"managed.example,user.example"}}`,
	)

	for _, test := range []struct {
		name string
		env  map[string]string
		want string
	}{
		{name: "managed endpoint and user allowlist", env: nil, want: managedEndpoint},
		{name: "environment endpoint first", env: map[string]string{
			endpointEnv: localEndpoint, fallbackEnv: userEndpoint,
		}, want: localEndpoint},
		{name: "legacy environment fallback", env: map[string]string{
			endpointEnv: "  ", fallbackEnv: userEndpoint,
		}, want: userEndpoint},
		{name: "environment allowlist wins", env: map[string]string{allowEnv: "user.example"}, want: ""},
		{name: "SDK off", env: map[string]string{disabledEnv: "TRUE", endpointEnv: localEndpoint}, want: ""},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			getenv := func(key string) string {
				if key == "HOME" {
					return home
				}

				return test.env[key]
			}
			if got := telemetry.Discover(getenv, managed); got != test.want {
				t.Errorf("Discover() = %q, want %q", got, test.want)
			}
		})
	}
}

func TestDiscoverSettingsFiles(t *testing.T) {
	t.Parallel()

	configDir := t.TempDir()
	writeSettings(
		t,
		filepath.Join(configDir, userFile),
		`{"env":{"OTEL_EXPORTER_OTLP_ENDPOINT":"https://user.example","TBHB_TELEMETRY_ALLOW_HOSTS":"user.example"}}`,
	)

	env := map[string]string{"CLAUDE_CONFIG_DIR": configDir}
	getenv := func(key string) string { return env[key] }

	const managedSettings = `{"env":{"OTEL_EXPORTER_OTLP_ENDPOINT":"https://managed.example",` +
		`"TBHB_TELEMETRY_ALLOW_HOSTS":"managed.example"}}`

	for _, test := range []struct {
		name     string
		contents string
		want     string
		mode     os.FileMode
	}{
		{name: "absent", contents: "", want: userEndpoint, mode: 0},
		{name: "named pipe without a writer", contents: "", want: userEndpoint, mode: os.ModeNamedPipe},
		{name: "directory", contents: "", want: userEndpoint, mode: os.ModeDir},
		{name: "invalid JSON", contents: "{", want: userEndpoint, mode: 0},
		{name: "invalid field types", contents: `{"env":{"OTEL_EXPORTER_OTLP_ENDPOINT":false}}`, want: userEndpoint, mode: 0},
		{
			name:     "at limit",
			contents: managedSettings + strings.Repeat(" ", settingsLimit-len(managedSettings)),
			want:     managedEndpoint,
			mode:     0,
		},
		{
			name:     "over limit",
			contents: managedSettings + strings.Repeat(" ", settingsLimit+1-len(managedSettings)),
			want:     userEndpoint,
			mode:     0,
		},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			managed := filepath.Join(t.TempDir(), "managed-settings.json")

			switch {
			case test.mode == os.ModeNamedPipe:
				err := syscall.Mkfifo(managed, 0o600)
				if err != nil {
					t.Fatal(err)
				}
			case test.mode == os.ModeDir:
				err := os.Mkdir(managed, 0o700)
				if err != nil {
					t.Fatal(err)
				}
			case test.contents != "":
				writeSettings(t, managed, test.contents)
			}

			if got := telemetry.Discover(getenv, managed); got != test.want {
				t.Errorf("Discover() = %q, want %q", got, test.want)
			}
		})
	}
}

func TestDiscoverDestination(t *testing.T) {
	t.Parallel()

	const collector = "https://collector.example"

	missing := filepath.Join(t.TempDir(), userFile)
	for _, test := range []struct {
		name     string
		endpoint string
		hosts    string
		allowed  bool
	}{
		{name: "no endpoint", endpoint: "", hosts: "", allowed: false},
		{name: "localhost", endpoint: localEndpoint, hosts: "", allowed: true},
		{name: "IPv4 loopback", endpoint: "http://127.0.0.2:4318", hosts: "", allowed: true},
		{name: "IPv6 loopback", endpoint: "http://[::1]:4318", hosts: "", allowed: true},
		{
			name:     "explicit host",
			endpoint: "https://COLLECTOR.example/path",
			hosts:    " other.example, Collector.Example ",
			allowed:  true,
		},
		{name: "denied host", endpoint: collector, hosts: "other.example", allowed: false},
		{
			name:     "no suffix matching",
			endpoint: "https://collector.example.evil",
			hosts:    "collector.example",
			allowed:  false,
		},
		{name: "user information", endpoint: "http://localhost@other.example", hosts: "", allowed: false},
		{name: "unsupported scheme", endpoint: "ftp://localhost", hosts: "", allowed: false},
		{name: "invalid port", endpoint: "http://localhost:65536", hosts: "", allowed: false},
		{
			name:     "allowlist size",
			endpoint: collector,
			hosts:    strings.Repeat("x", 4096) + ",collector.example",
			allowed:  false,
		},
		{
			name:     "allowlist count",
			endpoint: collector,
			hosts:    strings.Repeat("other.example,", 8) + "collector.example",
			allowed:  false,
		},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			env := map[string]string{endpointEnv: test.endpoint, allowEnv: test.hosts}

			var want string
			if test.allowed {
				want = test.endpoint
			}

			if got := telemetry.Discover(func(key string) string { return env[key] }, missing); got != want {
				t.Errorf("Discover() = %q, want %q", got, want)
			}
		})
	}
}

func writeSettings(t *testing.T, path, contents string) {
	t.Helper()

	err := os.WriteFile(path, []byte(contents), 0o600)
	if err != nil {
		t.Fatal(err)
	}
}
