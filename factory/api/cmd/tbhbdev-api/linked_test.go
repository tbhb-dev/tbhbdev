// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main_test

import (
	"bytes"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/support/process"
)

func TestLinkedCommands(t *testing.T) {
	t.Parallel()

	binary := os.Getenv("API_TEST_BINARY")
	if binary == "" {
		t.Skip("requires the Bazel-linked API binary")
	}
	binary = filepath.Join(os.Getenv("TEST_SRCDIR"), os.Getenv("TEST_WORKSPACE"), binary)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet || r.URL.Path != "/healthz" {
			http.NotFound(w, r)
			return
		}
		w.WriteHeader(http.StatusOK)
	}))
	t.Cleanup(server.Close)

	var stdout, stderr bytes.Buffer
	configDir := t.TempDir()
	command := process.Command{
		Path: binary, Args: []string{"version"},
		Env:    []string{"XDG_CONFIG_HOME=" + configDir, "XDG_CONFIG_DIRS=" + configDir},
		Stdout: &stdout, Stderr: &stderr,
	}
	runner := process.Runner{}
	if err := runner.Run(t.Context(), command); err != nil {
		t.Fatalf("version: %v: %s", err, &stderr)
	}
	version := strings.TrimSpace(stdout.String())
	if version == "" || stdout.String() != version+"\n" {
		t.Fatalf("plain version = %q", stdout.String())
	}
	stdout.Reset()
	command.Args = []string{"version", "--json"}
	if err := runner.Run(t.Context(), command); err != nil {
		t.Fatalf("version --json: %v: %s", err, &stderr)
	}
	if got, want := stdout.String(), `{"version":`+strconv.Quote(version)+"}\n"; got != want {
		t.Errorf("JSON version = %q, want %q", got, want)
	}

	command.Args = []string{"healthcheck"}
	command.Env = append(command.Env, "TBHBDEV_API_LISTEN="+server.Listener.Addr().String())
	if err := runner.Run(t.Context(), command); err != nil {
		t.Fatalf("healthcheck: %v: %s", err, &stderr)
	}
	command.Args = []string{"healthcheck", "--listen", "invalid", "--json"}
	if err := runner.Run(t.Context(), command); err == nil || !strings.Contains(stderr.String(), "parse listen address") {
		t.Errorf("healthcheck with invalid flag = %v, stderr = %q", err, stderr.String())
	}
}
