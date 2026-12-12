// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package servetest

import (
	"bytes"
	"context"
	"crypto/sha256"
	"database/sql"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/fergusstrange/embedded-postgres/v2/eptest"
	_ "github.com/lib/pq"

	"go.tbhb.dev/tbhbdev/factory/api/internal/cli"
)

const (
	callerToken = "test.cli.local-credential"
	waitFor     = 30 * time.Second
)

func TestServeUsesTheFactoryDatabase(t *testing.T) {
	configDir := t.TempDir()
	t.Setenv("XDG_CONFIG_HOME", configDir)
	t.Setenv("XDG_CONFIG_DIRS", configDir)

	postgres := eptest.Start(t)
	conn, err := sql.Open("postgres", postgres.ConnectionURL())
	if err != nil {
		t.Fatal(err)
	}
	// The table is the one golang-migrate keeps, which the db module's migrations fill.
	if _, err := conn.ExecContext(t.Context(),
		"CREATE TABLE schema_migrations (version bigint PRIMARY KEY, dirty boolean NOT NULL);"+
			"INSERT INTO schema_migrations VALUES (3, false)"); err != nil {
		t.Fatal(err)
	}

	urlFile := filepath.Join(t.TempDir(), "database_url")
	if err := os.WriteFile(urlFile, []byte(postgres.ConnectionURL()+"\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	t.Setenv("TBHBDEV_API_DATABASE_URL_FILE", urlFile)
	t.Setenv("TBHBDEV_API_ENVIRONMENT", "test")
	t.Setenv("TBHBDEV_API_CALLERS", fmt.Sprintf(`{"cli":"%x","bff":"%x"}`,
		sha256.Sum256([]byte(callerToken)), sha256.Sum256([]byte(bffToken))))
	github := stubGitHub(t)

	address := freeAddress(t)
	base := "http://" + address
	ctx, cancel := context.WithCancel(t.Context())
	var stdout, stderr bytes.Buffer
	done := make(chan int, 1)
	go func() { done <- cli.Run(ctx, []string{"serve", "--listen", address}, &stdout, &stderr).Int() }()
	t.Cleanup(func() {
		cancel()
		if code := <-done; code != 0 {
			t.Errorf("serve exit status = %d: %s", code, &stderr)
		}
	})

	waitForStatus(t, base+"/readyz", http.StatusOK)
	if status, body := get(t, base+"/v1/schema"); status != http.StatusOK || strings.TrimSpace(body) != `{"version":"3"}` {
		t.Errorf("/v1/schema = %d %q, want 200 with version 3", status, body)
	}
	t.Run("GitHub sessions", func(t *testing.T) { checkSessions(t, base, conn, github) })

	if _, err := conn.ExecContext(t.Context(), "UPDATE schema_migrations SET dirty = true"); err != nil {
		t.Fatal(err)
	}
	if status, _ := get(t, base+"/v1/schema"); status != http.StatusServiceUnavailable {
		t.Errorf("/v1/schema with a dirty schema = %d, want %d", status, http.StatusServiceUnavailable)
	}

	if err := conn.Close(); err != nil {
		t.Fatal(err)
	}
	if err := postgres.Close(); err != nil {
		t.Fatal(err)
	}
	waitForStatus(t, base+"/readyz", http.StatusServiceUnavailable)
	if status, _ := get(t, base+"/healthz"); status != http.StatusOK {
		t.Errorf("/healthz without a database = %d, want %d", status, http.StatusOK)
	}
}

func freeAddress(t *testing.T) string {
	t.Helper()

	var config net.ListenConfig
	listener, err := config.Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)

		return ""
	}
	defer listener.Close()

	return listener.Addr().String()
}

func get(t *testing.T, url string) (int, string) {
	t.Helper()
	return callAPI(t, http.MethodGet, url, "", callerToken)
}

func callAPI(t *testing.T, method, url, body, token string) (int, string) {
	t.Helper()
	request, err := http.NewRequestWithContext(t.Context(), method, url, strings.NewReader(body))
	if err != nil {
		t.Fatal(err)

		return 0, ""
	}
	request.Header.Set("Authorization", "Bearer "+token)
	response, err := http.DefaultClient.Do(request)
	if err != nil {
		return 0, err.Error()
	}
	defer response.Body.Close()
	data, _ := io.ReadAll(response.Body)

	return response.StatusCode, string(data)
}

func waitForStatus(t *testing.T, url string, want int) {
	t.Helper()

	var got int
	deadline := time.Now().Add(waitFor)
	for time.Now().Before(deadline) {
		if got, _ = get(t, url); got == want {
			return
		}
		time.Sleep(100 * time.Millisecond)
	}
	t.Fatalf("%s = %d after %s, want %d", url, got, waitFor, want)
}
