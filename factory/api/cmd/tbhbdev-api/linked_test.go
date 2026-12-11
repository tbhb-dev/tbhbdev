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

	var stdout, stderr bytes.Buffer
	command := linkedAPI(t, &stdout, &stderr)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet || r.URL.Path != "/healthz" {
			http.NotFound(w, r)
			return
		}
		w.WriteHeader(http.StatusOK)
	}))
	t.Cleanup(server.Close)

	command.Args = []string{"version"}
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
	for _, flag := range []string{"--version", "-V"} {
		stdout.Reset()
		command.Args = []string{flag}
		if err := runner.Run(t.Context(), command); err != nil {
			t.Fatalf("%s: %v: %s", flag, err, &stderr)
		}
		if got, want := stdout.String(), "tbhbdev-api version "+version+"\n"; got != want {
			t.Errorf("%s = %q, want %q", flag, got, want)
		}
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

	var stdout, stderr bytes.Buffer
	command := linkedAPI(t, &stdout, &stderr)
	baseEnv := command.Env
	runner := process.Runner{}
	command.Args = []string{"version"}
	if err := runner.Run(t.Context(), command); err != nil {
		t.Fatalf("version: %v: %s", err, &stderr)
	}
	version := strings.TrimSpace(stdout.String())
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
			stdout.Reset()
			stderr.Reset()
			command.Args = test.args
			command.Env = append(baseEnv, "TBHBDEV_OUTPUT="+test.mode)
			err := runner.Run(t.Context(), command)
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

func TestLinkedUsage(t *testing.T) {
	t.Parallel()

	var stdout, stderr bytes.Buffer
	command := linkedAPI(t, &stdout, &stderr)
	runner := process.Runner{}
	command.Args = []string{"--help"}
	if err := runner.Run(t.Context(), command); err != nil {
		t.Fatalf("help: %v: %s", err, &stderr)
	}
	for _, text := range []string{"Usage:", "serve", "version", "--format"} {
		if !strings.Contains(stdout.String(), text) {
			t.Errorf("help = %q, want %q", stdout.String(), text)
		}
	}

	for _, test := range []struct {
		name string
		args []string
		want string
		hint string
	}{
		{"missing command", nil, "a command is required", "Run tbhbdev-api --help."},
		{"unknown command", []string{"unknown"}, `unknown command "unknown"`, "Run tbhbdev-api --help."},
		{"extra argument", []string{"version", "extra"}, `unknown command "extra"`, "Run tbhbdev-api version --help."},
		{"unknown flag", []string{"serve", "--unknown"}, "unknown flag: --unknown", "Run tbhbdev-api serve --help."},
		{"serve without a database URL file", []string{"serve"}, "database URL file is required", "TBHBDEV_API_DATABASE_URL_FILE"},
	} {
		t.Run(test.name, func(t *testing.T) {
			stdout.Reset()
			stderr.Reset()
			command.Args = test.args
			err := runner.Run(t.Context(), command)
			exit, ok := errors.AsType[*exec.ExitError](err)
			if !ok || exit.ExitCode() != 1 {
				t.Errorf("%v: want exit 1, got %v", test.args, err)
			}
			if stdout.Len() != 0 || !strings.Contains(stderr.String(), test.want) || !strings.Contains(stderr.String(), test.hint) {
				t.Errorf("%v: stdout = %q, stderr = %q, want stderr containing %q and %q", test.args, &stdout, &stderr, test.want, test.hint)
			}
		})
	}
}

func linkedAPI(t *testing.T, stdout, stderr *bytes.Buffer) process.Command {
	t.Helper()

	binary := os.Getenv("API_TEST_BINARY")
	if binary == "" {
		t.Skip("requires the Bazel-linked API binary")
	}
	configDir := t.TempDir()
	return process.Command{
		Path:   filepath.Join(os.Getenv("TEST_SRCDIR"), os.Getenv("TEST_WORKSPACE"), binary),
		Env:    []string{"XDG_CONFIG_HOME=" + configDir, "XDG_CONFIG_DIRS=" + configDir},
		Stdout: stdout, Stderr: stderr,
	}
}
