// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package servetest

import (
	"database/sql"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
)

const bffToken = "test.bff.local-credential"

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
	t.Setenv("TBHBDEV_API_GITHUB_CLIENT_ID", "client-id")
	t.Setenv("TBHBDEV_API_GITHUB_ORG", "example")
	for name, value := range map[string]string{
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
	for code, want := range map[string]string{"bad_verification_code": "bad_code", "incorrect_client_credentials": "client_credentials"} {
		if got := exchange(code, bffToken, 400); !strings.Contains(got, want) {
			t.Errorf("exchange %q = %s, want %s", code, got, want)
		}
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
