// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package e2e_test

import (
	"bytes"
	"io"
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

	var (
		lock     sync.Mutex
		requests = map[string]int{}
		bodies   = map[string]string{}
	)

	server := httptest.NewServer(http.HandlerFunc(func(_ http.ResponseWriter, request *http.Request) {
		body, err := io.ReadAll(request.Body)
		if err != nil {
			return
		}

		lock.Lock()
		defer lock.Unlock()

		requests[request.URL.Path]++
		bodies[request.URL.Path] = string(body)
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

	lock.Lock()
	defer lock.Unlock()

	if len(requests) != 2 || requests["/v1/traces"] != 1 || requests["/v1/logs"] != 1 {
		t.Errorf("requests = %v, want one export each to /v1/traces and /v1/logs", requests)
	}

	for path, body := range bodies {
		for _, want := range []string{"tbhbdev.command", "tbhbdev.exit_status"} {
			if !strings.Contains(body, want) {
				t.Errorf("%s body lacks %q", path, want)
			}
		}
	}
}
