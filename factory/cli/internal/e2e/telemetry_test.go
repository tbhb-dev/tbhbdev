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
	"sync/atomic"
	"testing"
)

const hookDenyStatus = 2

func TestHookExportsSpanAndLog(t *testing.T) {
	t.Parallel()

	rel := os.Getenv("TBHBDEV_NEXT_E2E_BINARY")
	if rel == "" {
		t.Skip("TBHBDEV_NEXT_E2E_BINARY is not set")
	}

	var requests atomic.Int32

	server := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) {
		requests.Add(1)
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

	if requests.Load() != 2 {
		t.Errorf("requests = %d, want one trace and one log export", requests.Load())
	}
}
