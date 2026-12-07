// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package telemetry_test

import (
	"context"
	"errors"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"syscall"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/telemetry"
)

const (
	testEndpointURL  = "http://collector.example.test:4318"
	testAllowHost    = "collector.example.test"
	maxSettingsBytes = 64 * 1024
)

var (
	errUnexpectedDial = errors.New("unexpected dial")
	errAllowedDial    = errors.New("allowed dial")
)

func writeFile(t *testing.T, path, content string) {
	t.Helper()

	err := os.WriteFile(path, []byte(content), 0o600)
	if err != nil {
		t.Fatalf("write: %v", err)
	}
}

func mustResolve(t *testing.T, dir, managed string, env map[string]string) telemetry.Settings {
	t.Helper()

	got, err := telemetry.Resolve(telemetry.Options{
		Getenv: func(key string) string { return env[key] }, ManagedPath: managed,
		HomeDir: func() (string, error) { return dir, nil },
	})
	if err != nil {
		t.Fatalf("Resolve() error = %v", err)
	}

	return got
}

func TestResolvePrecedence(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	managed, claudeDir := filepath.Join(dir, "managed.json"), filepath.Join(dir, "claude")

	for _, sub := range []string{claudeDir, filepath.Join(dir, ".claude")} {
		err := os.MkdirAll(sub, 0o750)
		if err != nil {
			t.Fatalf("mkdir: %v", err)
		}
	}

	writeFile(t, managed, `{"env":{"OTEL_EXPORTER_OTLP_ENDPOINT":"http://managed.example.test:4318",`+
		`"TBHB_TELEMETRY_ALLOW_HOSTS":"`+testAllowHost+`"}}`)
	writeFile(t, filepath.Join(claudeDir, "settings.json"), `{"env":{"OTEL_EXPORTER_OTLP_ENDPOINT":`+
		`"http://user.example.test:4318","TBHB_TELEMETRY_ALLOW_HOSTS":"user.example.test","OTEL_SDK_DISABLED":"true"}}`)
	writeFile(t, filepath.Join(dir, ".claude", "settings.json"),
		`{"env":{"OTEL_EXPORTER_OTLP_ENDPOINT":"http://127.0.0.1:4318"}}`)

	off := mustResolve(t, dir, managed, map[string]string{"OTEL_SDK_DISABLED": "TRUE"})
	if !off.Disabled || off.Allowed {
		t.Fatalf("off switch got %+v", off)
	}

	merged := mustResolve(t, dir, managed, map[string]string{
		"TBHB_TELEMETRY_ENDPOINT": testEndpointURL, "CLAUDE_CONFIG_DIR": claudeDir,
	})
	if merged.Disabled || !merged.Allowed || merged.Endpoint != testEndpointURL ||
		merged.EndpointSource != telemetry.SourceEnvironment ||
		merged.AllowHosts != testAllowHost || merged.AllowHostsSource != telemetry.SourceManaged {
		t.Fatalf("merged got %+v", merged)
	}

	user := mustResolve(t, dir, filepath.Join(dir, "absent.json"), nil)
	if !user.Allowed || user.EndpointSource != telemetry.SourceUser {
		t.Fatalf("user got %+v", user)
	}

	var opts telemetry.Options

	opts.Getenv = func(key string) string {
		return map[string]string{"OTEL_EXPORTER_OTLP_ENDPOINT": "ftp://collector.example.test:4318"}[key]
	}

	_, err := telemetry.Resolve(opts)
	if !errors.Is(err, telemetry.ErrInvalidEndpoint) {
		t.Fatalf("invalid env error = %v", err)
	}
}

func TestResolveFileEdgeCases(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	fifo, nonReg := filepath.Join(dir, "fifo.json"), filepath.Join(dir, "dir.json")

	err := syscall.Mkfifo(fifo, 0o600)
	if err != nil {
		t.Fatalf("mkfifo: %v", err)
	}

	err = os.Mkdir(nonReg, 0o750)
	if err != nil {
		t.Fatalf("mkdir: %v", err)
	}

	payload := `{"env":{"OTEL_EXPORTER_OTLP_ENDPOINT":"http://localhost:4318"}}`
	oversized := filepath.Join(dir, "over.json")
	exact := filepath.Join(dir, "exact.json")
	bad := filepath.Join(dir, "bad.json")

	writeFile(t, oversized, payload+strings.Repeat(" ", maxSettingsBytes+1-len(payload)))
	writeFile(t, exact, payload+strings.Repeat(" ", maxSettingsBytes-len(payload)))
	writeFile(t, bad, `{"env":[]}`)

	for _, entry := range []struct {
		path   string
		want   telemetry.FileStatus
		wantOK bool
	}{
		{filepath.Join(dir, "missing.json"), telemetry.FileStatusAbsent, false},
		{fifo, telemetry.FileStatusNamedPipe, false},
		{nonReg, telemetry.FileStatusNonRegular, false},
		{oversized, telemetry.FileStatusOversized, false},
		{exact, telemetry.FileStatusLoaded, true},
		{bad, telemetry.FileStatusInvalid, false},
	} {
		got := mustResolve(t, dir, entry.path, nil)
		if got.ManagedStatus != entry.want || got.Allowed != entry.wantOK {
			t.Fatalf("path=%s got (%q, %v)", entry.path, got.ManagedStatus, got.Allowed)
		}
	}
}

func TestAllowlistDialBlocking(t *testing.T) {
	t.Parallel()

	var dials atomic.Int32

	base := new(http.Transport)
	base.DialContext = func(_ context.Context, _, addr string) (net.Conn, error) {
		dials.Add(1)

		if strings.HasPrefix(addr, "blocked.") {
			return nil, errUnexpectedDial
		}

		return nil, errAllowedDial
	}

	transport := telemetry.NewTransport(base, testAllowHost)

	_, err := transport.DialContext(context.Background(), "tcp", "blocked.example.test:4318")
	if !errors.Is(err, telemetry.ErrDisallowedDestination) || dials.Load() != 0 {
		t.Fatalf("err=%v dials=%d", err, dials.Load())
	}

	_, err = transport.DialContext(context.Background(), "tcp", "127.0.0.1:4318")
	if !errors.Is(err, errAllowedDial) || dials.Load() != 1 {
		t.Fatalf("err=%v dials=%d", err, dials.Load())
	}
}
