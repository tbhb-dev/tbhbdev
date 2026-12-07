// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package telemetry_test

import (
	"context"
	"errors"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"syscall"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/telemetry"
)

const (
	testEndpointURL     = "http://collector.example.test:4318"
	testUserEndpointURL = "http://user.example.test:4318"
	testAllowHost       = "collector.example.test"
	maxSettingsBytes    = 64 * 1024
)

var errUnexpectedDial = errors.New("unexpected dial")

func mapGetenv(values map[string]string) func(string) string {
	return func(key string) string {
		return values[key]
	}
}

func writeJSONFile(t *testing.T, path, content string) {
	t.Helper()

	err := os.MkdirAll(filepath.Dir(path), 0o750)
	if err != nil {
		t.Fatalf("mkdir %s: %v", path, err)
	}

	err = os.WriteFile(path, []byte(content), 0o600)
	if err != nil {
		t.Fatalf("write %s: %v", path, err)
	}
}

func mustResolve(t *testing.T, dir, managed string, env map[string]string) telemetry.Settings {
	t.Helper()

	got, err := telemetry.Resolve(telemetry.Options{
		Getenv:      mapGetenv(env),
		ManagedPath: managed,
		HomeDir:     func() (string, error) { return dir, nil },
	})
	if err != nil {
		t.Fatalf("Resolve() error = %v", err)
	}

	return got
}

func TestResolveOffSwitchSkipsDiscovery(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	managed := filepath.Join(dir, "managed.json")
	writeJSONFile(t, managed, `{"env":{"OTEL_EXPORTER_OTLP_ENDPOINT":"`+testEndpointURL+`"}}`)

	got := mustResolve(t, dir, managed, map[string]string{"OTEL_SDK_DISABLED": "TRUE"})
	if !got.Disabled {
		t.Fatalf("Disabled = false, want true")
	}

	if got.ManagedStatus != telemetry.FileStatusSkipped || got.UserStatus != telemetry.FileStatusSkipped {
		t.Fatalf("statuses = (%q, %q), want skipped", got.ManagedStatus, got.UserStatus)
	}

	if got.Endpoint != "" || got.Allowed {
		t.Fatalf("got endpoint %q allowed=%v, want empty and disallowed", got.Endpoint, got.Allowed)
	}
}

func assertSource(
	t *testing.T,
	label, gotVal, wantVal string,
	gotSrc, wantSrc telemetry.Source,
) {
	t.Helper()

	if gotVal != wantVal || gotSrc != wantSrc {
		t.Fatalf("%s = (%q, %q), want (%q, %q)", label, gotVal, gotSrc, wantVal, wantSrc)
	}
}

func TestResolvePrecedenceAndPartialMerge(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	managed := filepath.Join(dir, "managed.json")
	claudeDir := filepath.Join(dir, "claude")
	user := filepath.Join(claudeDir, "settings.json")

	managedJSON := `{"env":{"OTEL_EXPORTER_OTLP_ENDPOINT":"http://managed.example.test:4318",` +
		`"TBHB_TELEMETRY_ALLOW_HOSTS":"` + testAllowHost + `"}}`
	userJSON := `{"env":{"OTEL_EXPORTER_OTLP_ENDPOINT":"` + testUserEndpointURL +
		`","TBHB_TELEMETRY_ALLOW_HOSTS":"user.example.test","OTEL_SDK_DISABLED":"true"}}`

	writeJSONFile(t, managed, managedJSON)
	writeJSONFile(t, user, userJSON)

	got := mustResolve(t, dir, managed, map[string]string{
		"TBHB_TELEMETRY_ENDPOINT": testEndpointURL,
		"CLAUDE_CONFIG_DIR":       claudeDir,
	})
	if got.Disabled {
		t.Fatalf("Disabled = true, want false (settings must not set OTEL_SDK_DISABLED)")
	}

	assertSource(t, "Endpoint", got.Endpoint, testEndpointURL, got.EndpointSource, telemetry.SourceEnvironment)
	assertSource(t, "AllowHosts", got.AllowHosts, testAllowHost, got.AllowHostsSource, telemetry.SourceManaged)

	if !got.Allowed || got.UserStatus != telemetry.FileStatusSkipped {
		t.Fatalf("Allowed=%v UserStatus=%q, want true and skipped", got.Allowed, got.UserStatus)
	}
}

func TestResolveUserSettingsFromDefaultHome(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	managed := filepath.Join(dir, "missing-managed.json")
	user := filepath.Join(dir, ".claude", "settings.json")
	writeJSONFile(t, user, `{"env":{"OTEL_EXPORTER_OTLP_ENDPOINT":"http://127.0.0.1:4318"}}`)

	got := mustResolve(t, dir, managed, nil)
	if got.Endpoint != "http://127.0.0.1:4318" || got.EndpointSource != telemetry.SourceUser {
		t.Fatalf("Endpoint = (%q, %q), want user loopback", got.Endpoint, got.EndpointSource)
	}

	if !got.Allowed {
		t.Fatalf("Allowed = false, want true for loopback")
	}

	if got.ManagedStatus != telemetry.FileStatusAbsent || got.UserStatus != telemetry.FileStatusLoaded {
		t.Fatalf("statuses = (%q, %q), want (absent, loaded)", got.ManagedStatus, got.UserStatus)
	}
}

func TestResolveInvalidEnvironmentEndpoint(t *testing.T) {
	t.Parallel()

	var opts telemetry.Options

	opts.Getenv = mapGetenv(map[string]string{
		"OTEL_EXPORTER_OTLP_ENDPOINT": "ftp://collector.example.test:4318",
	})

	_, err := telemetry.Resolve(opts)
	if !errors.Is(err, telemetry.ErrInvalidEndpoint) {
		t.Fatalf("Resolve() error = %v, want ErrInvalidEndpoint", err)
	}
}

func TestResolveNamedPipeIsNonBlocking(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	fifo := filepath.Join(dir, "managed.json")

	err := syscall.Mkfifo(fifo, 0o600)
	if err != nil {
		t.Fatalf("mkfifo: %v", err)
	}

	user := filepath.Join(dir, ".claude", "settings.json")
	writeJSONFile(t, user, `{"env":{"OTEL_EXPORTER_OTLP_ENDPOINT":"http://localhost:4318"}}`)

	got := mustResolve(t, dir, fifo, nil)
	if got.ManagedStatus != telemetry.FileStatusNamedPipe {
		t.Fatalf("ManagedStatus = %q, want %q", got.ManagedStatus, telemetry.FileStatusNamedPipe)
	}

	if got.Endpoint != "http://localhost:4318" || got.EndpointSource != telemetry.SourceUser {
		t.Fatalf("Endpoint = (%q, %q), want fallback to user", got.Endpoint, got.EndpointSource)
	}
}

func TestResolveNonRegularFileRejected(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	managedDir := filepath.Join(dir, "managed-dir")

	err := os.Mkdir(managedDir, 0o750)
	if err != nil {
		t.Fatalf("mkdir: %v", err)
	}

	got := mustResolve(t, dir, managedDir, nil)
	if got.ManagedStatus != telemetry.FileStatusNonRegular {
		t.Fatalf("ManagedStatus = %q, want %q", got.ManagedStatus, telemetry.FileStatusNonRegular)
	}

	if got.UserStatus != telemetry.FileStatusAbsent {
		t.Fatalf("UserStatus = %q, want %q", got.UserStatus, telemetry.FileStatusAbsent)
	}
}

func TestResolveOversizedAndExactLimit(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	managed := filepath.Join(dir, "managed.json")
	user := filepath.Join(dir, ".claude", "settings.json")

	payload := `{"env":{"OTEL_EXPORTER_OTLP_ENDPOINT":"http://localhost:4318"}}`
	oversized := payload + strings.Repeat(" ", maxSettingsBytes+1-len(payload))
	exact := payload + strings.Repeat(" ", maxSettingsBytes-len(payload))

	writeJSONFile(t, managed, oversized)
	writeJSONFile(t, user, exact)

	got := mustResolve(t, dir, managed, nil)
	if got.ManagedStatus != telemetry.FileStatusOversized {
		t.Fatalf("ManagedStatus = %q, want %q", got.ManagedStatus, telemetry.FileStatusOversized)
	}

	if got.UserStatus != telemetry.FileStatusLoaded {
		t.Fatalf("UserStatus = %q, want %q", got.UserStatus, telemetry.FileStatusLoaded)
	}

	if got.EndpointSource != telemetry.SourceUser {
		t.Fatalf("EndpointSource = %q, want %q", got.EndpointSource, telemetry.SourceUser)
	}
}

func TestResolveInvalidJSON(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	managed := filepath.Join(dir, "managed.json")
	writeJSONFile(t, managed, `{"env":[]}`)

	got := mustResolve(t, dir, managed, nil)
	if got.ManagedStatus != telemetry.FileStatusInvalid {
		t.Fatalf("ManagedStatus = %q, want %q", got.ManagedStatus, telemetry.FileStatusInvalid)
	}
}

func TestAllowlistBlocksDisallowedDial(t *testing.T) {
	t.Parallel()

	var dials atomic.Int32

	base := new(http.Transport)
	base.DialContext = func(_ context.Context, _, _ string) (net.Conn, error) {
		dials.Add(1)

		return nil, errUnexpectedDial
	}

	client := new(http.Client)
	client.Transport = telemetry.NewTransport(base, testAllowHost)

	req, err := http.NewRequestWithContext(
		context.Background(),
		http.MethodPost,
		"http://blocked.example.test:4318/v1/traces",
		nil,
	)
	if err != nil {
		t.Fatalf("NewRequestWithContext: %v", err)
	}

	resp, err := client.Do(req)
	if resp != nil {
		closeErr := resp.Body.Close()
		if closeErr != nil {
			t.Fatalf("Body.Close: %v", closeErr)
		}
	}

	if !errors.Is(err, telemetry.ErrDisallowedDestination) {
		t.Fatalf("Do() error = %v, want ErrDisallowedDestination", err)
	}

	if got := dials.Load(); got != 0 {
		t.Fatalf("dials = %d, want 0", got)
	}
}

func TestAllowlistAllowsLoopbackDial(t *testing.T) {
	t.Parallel()

	srv := httptest.NewServer(http.HandlerFunc(func(writer http.ResponseWriter, _ *http.Request) {
		writer.WriteHeader(http.StatusOK)
	}))
	defer srv.Close()

	var dials atomic.Int32

	dialer := new(net.Dialer)
	base := new(http.Transport)
	base.DialContext = func(ctx context.Context, network, addr string) (net.Conn, error) {
		dials.Add(1)

		return dialer.DialContext(ctx, network, addr)
	}

	client := new(http.Client)
	client.Transport = telemetry.NewTransport(base, "")

	req, err := http.NewRequestWithContext(context.Background(), http.MethodGet, srv.URL, nil)
	if err != nil {
		t.Fatalf("NewRequestWithContext: %v", err)
	}

	resp, err := client.Do(req)
	if err != nil {
		t.Fatalf("Do() error = %v", err)
	}

	closeErr := resp.Body.Close()
	if closeErr != nil {
		t.Fatalf("Body.Close: %v", closeErr)
	}

	if got := dials.Load(); got != 1 {
		t.Fatalf("dials = %d, want 1", got)
	}
}
