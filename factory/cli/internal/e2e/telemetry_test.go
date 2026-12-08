// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package e2e_test

import (
	"bytes"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"testing"
)

const hookDenyStatus = 2

func TestHookExportsSpanAndLog(t *testing.T) {
	t.Parallel()

	rel := os.Getenv("TBHBDEV_NEXT_E2E_BINARY")
	if rel == "" {
		t.Skip("TBHBDEV_NEXT_E2E_BINARY is not set")
	}

	var guard sync.Mutex

	paths := map[string]int{}
	server := httptest.NewServer(http.HandlerFunc(func(response http.ResponseWriter, request *http.Request) {
		guard.Lock()
		paths[request.URL.Path]++
		guard.Unlock()
		response.WriteHeader(http.StatusOK)
	}))
	t.Cleanup(server.Close)

	home := t.TempDir()

	var stdout, stderr bytes.Buffer

	binary := filepath.Join(os.Getenv("TEST_SRCDIR"), rel)

	var cmd exec.Cmd

	cmd.Path, cmd.Args = binary, []string{binary, "hook", "--", "arg"}
	cmd.Env = []string{
		"HOME=" + home,
		"CLAUDE_CONFIG_DIR=" + home,
		"OTEL_EXPORTER_OTLP_ENDPOINT=" + server.URL,
		"TBHB_TELEMETRY_ALLOW_HOSTS=127.0.0.1",
	}
	cmd.Stdin = strings.NewReader("deny\n")
	cmd.Stdout, cmd.Stderr = &stdout, &stderr

	err := cmd.Run()
	if cmd.ProcessState == nil || cmd.ProcessState.ExitCode() != hookDenyStatus {
		t.Fatalf("exit = %v, want status %d", err, hookDenyStatus)
	}

	if want := `{"decision":"deny","args":["--","arg"]}` + "\n"; stdout.String() != want {
		t.Errorf("stdout = %q, want %q", stdout.String(), want)
	}

	if stderr.Len() != 0 {
		t.Errorf("stderr = %q, want empty", stderr.String())
	}

	guard.Lock()
	defer guard.Unlock()

	if paths["/v1/traces"] != 1 || paths["/v1/logs"] != 1 {
		t.Errorf("requests = %v, want one to /v1/traces and one to /v1/logs", paths)
	}
}
