// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package servetest

import (
	"bytes"
	"context"
	"crypto/sha256"
	"database/sql"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/fergusstrange/embedded-postgres/v2/eptest"
	_ "github.com/lib/pq"

	"go.tbhb.dev/tbhbdev/factory/api/internal/cli"
)

const (
	bffToken    = "test.bff-web.local-credential"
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
	t.Setenv("TBHBDEV_API_CALLERS", fmt.Sprintf(`{"cli":"%x","bff-web":"%x"}`,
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

type githubStub struct {
	http.RoundTripper
	revoked atomic.Bool
}

func (stub *githubStub) RoundTrip(r *http.Request) (*http.Response, error) {
	reply := httptest.NewRecorder()
	reply.Header().Set("Content-Type", "application/json")
	switch r.URL.Path {
	case "/login/oauth/access_token":
		switch r.FormValue("code") {
		case "bad_verification_code", "incorrect_client_credentials":
			fmt.Fprintf(reply, `{"error":%q}`, r.FormValue("code"))
		default:
			fmt.Fprintf(reply, `{"access_token":%q,"refresh_token":"refresh","expires_in":28800,"refresh_token_expires_in":15811200}`, r.FormValue("code"))
		}
	case "/user":
		fmt.Fprint(reply, `{"id":41,"login":"octocat"}`)
	case "/user/memberships/orgs/example":
		state := "active"
		if r.Header.Get("Authorization") == "Bearer pending" {
			state = "pending"
		}
		fmt.Fprintf(reply, `{"state":%q}`, state)
	case "/applications/client-id/token":
		body, _ := io.ReadAll(r.Body)
		id, secret, _ := r.BasicAuth()
		if r.Method == http.MethodDelete && id == "client-id" && secret == "client-secret" && string(body) == `{"access_token":"access"}` {
			stub.revoked.Store(true)
		}
		reply.WriteHeader(http.StatusNoContent)
	default:
		return stub.RoundTripper.RoundTrip(r)
	}
	return reply.Result(), nil
}

func stubGitHub(t *testing.T) *githubStub {
	t.Helper()
	t.Setenv("TBHBDEV_API_GITHUB_ORG", "example")
	for name, value := range map[string]string{
		"GITHUB_CLIENT_ID":     "client-id",
		"GITHUB_CLIENT_SECRET": "client-secret",
		"TOKEN_KEYS":           "test:" + strings.Repeat("12", 32),
	} {
		file := filepath.Join(t.TempDir(), name)
		if err := os.WriteFile(file, []byte(value), 0o600); err != nil {
			t.Fatal(err)
		}
		t.Setenv("TBHBDEV_API_"+name+"_FILE", file)
	}
	original := http.DefaultTransport
	stub := &githubStub{RoundTripper: original}
	http.DefaultTransport = stub
	t.Cleanup(func() { http.DefaultTransport = original })
	return stub
}

func checkSessions(t *testing.T, base string, conn *sql.DB, stub *githubStub) {
	t.Helper()
	migration, err := os.ReadFile("../../../../db/internal/schema/migrations/0002_users_and_sessions.up.sql")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := conn.ExecContext(t.Context(), string(migration)); err != nil {
		t.Fatal(err)
	}
	call := func(method, path, body, token string, want int) string {
		t.Helper()
		status, data := callAPI(t, method, base+path, body, token)
		if status != want {
			t.Fatalf("%s %s = %d %q, want %d", method, path, status, data, want)
		}
		return data
	}
	exchange := func(code, token string, want int) string {
		t.Helper()
		return call(http.MethodPost, "/v1/sessions", fmt.Sprintf(
			`{"provider":"github","code":%q,"verifier":"proof","redirect_uri":"https://example.test/auth/callback/github"}`, code), token, want)
	}
	exchange("access", callerToken, 403)
	if got := exchange("bad_verification_code", bffToken, 400); !strings.Contains(got, "bad_code") {
		t.Errorf("exchange bad verification code = %s, want bad_code", got)
	}
	if got := exchange("incorrect_client_credentials", bffToken, 502); !strings.Contains(got, "client_credentials") {
		t.Errorf("exchange incorrect client credentials = %s, want client_credentials", got)
	}
	exchange("pending", bffToken, 403)
	call(http.MethodGet, "/v1/sessions/invalid", "", bffToken, 401)
	call(http.MethodDelete, "/v1/sessions/invalid", "", bffToken, 204)
	var created struct {
		ID   string          `json:"session_id"`
		User json.RawMessage `json:"user"`
	}
	if err := json.Unmarshal([]byte(exchange("access", bffToken, 201)), &created); err != nil || created.ID == "" {
		t.Fatalf("session ID = %q, error = %v", created.ID, err)
	}
	var count int
	if err := conn.QueryRowContext(t.Context(), `SELECT count(*) FROM user_sessions
		WHERE id = $1 AND access_token_sealed <> 'access' AND refresh_token_sealed <> 'refresh' AND key_id = 'test'`, created.ID).Scan(&count); err != nil || count != 1 {
		t.Fatalf("sealed session count = %d, error = %v", count, err)
	}
	path := "/v1/sessions/" + created.ID
	if got := call(http.MethodGet, path, "", bffToken, 200); strings.TrimSpace(got) != string(created.User) {
		t.Errorf("session user = %s, want %s", got, created.User)
	}
	call(http.MethodDelete, path, "", bffToken, 204)
	call(http.MethodGet, path, "", bffToken, 401)
	if !stub.revoked.Load() {
		t.Error("GitHub did not receive the access token revocation")
	}
}
