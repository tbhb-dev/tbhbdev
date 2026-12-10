// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main_test

import (
	"bytes"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/support/process"
)

var _ error = (*exec.ExitError)(nil)

func TestLinkedCommands(t *testing.T) {
	t.Parallel()

	binary := linkedBinary(t)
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

func TestLinkedVersionFlags(t *testing.T) {
	t.Parallel()

	binary := linkedBinary(t)
	configDir := t.TempDir()
	baseEnv := []string{"XDG_CONFIG_HOME=" + configDir, "XDG_CONFIG_DIRS=" + configDir}
	runner := process.Runner{}
	var versionOutput bytes.Buffer
	if err := runner.Run(t.Context(), process.Command{
		Path: binary, Args: []string{"version"}, Env: baseEnv, Stdout: &versionOutput,
	}); err != nil {
		t.Fatalf("version: %v", err)
	}
	version := strings.TrimSpace(versionOutput.String())
	jsonVersion := `{"version":` + strconv.Quote(version) + "}\n"

	for _, test := range []struct {
		name, mode, stdout, stderr string
		args                       []string
		status                     int
	}{
		{name: "plain", args: []string{"--version"}, stdout: "tbhbdev-api version " + version + "\n"},
		{name: "explicit JSON", args: []string{"--version", "--json"}, mode: "plain", stdout: jsonVersion},
		{name: "environment JSON", args: []string{"-V"}, mode: "json", stdout: jsonVersion},
		{name: "invalid mode", args: []string{"-V"}, mode: "invalid", status: 1,
			stderr: "TBHBDEV_OUTPUT must be json, plain, or human\n"},
		{name: "conflicting modes", args: []string{"--version", "--json", "--plain"}, mode: "json", status: 1,
			stderr: "conflicting output modes\n"},
	} {
		t.Run(test.name, func(t *testing.T) {
			var stdout, stderr bytes.Buffer
			err := runner.Run(t.Context(), process.Command{
				Path: binary, Args: test.args, Env: append(baseEnv, "TBHBDEV_OUTPUT="+test.mode),
				Stdout: &stdout, Stderr: &stderr,
			})
			status := 0
			if err != nil {
				exit, ok := errors.AsType[*exec.ExitError](err)
				if !ok {
					t.Fatal(err)
				}
				status = exit.ExitCode()
			}
			if status != test.status || stdout.String() != test.stdout || stderr.String() != test.stderr {
				t.Errorf("status %d, stdout %q, stderr %q, want %d, %q, %q",
					status, stdout.String(), stderr.String(), test.status, test.stdout, test.stderr)
			}
		})
	}
}

func linkedBinary(t *testing.T) string {
	t.Helper()

	binary := os.Getenv("API_TEST_BINARY")
	if binary == "" {
		t.Skip("requires the Bazel-linked API binary")
	}
	return filepath.Join(os.Getenv("TEST_SRCDIR"), os.Getenv("TEST_WORKSPACE"), binary)
}
