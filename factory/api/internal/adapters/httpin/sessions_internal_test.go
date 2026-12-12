// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package httpin

import (
	"context"
	"crypto/sha256"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/tbhb-dev/tbhbdev/factory/auth/session"

	"go.tbhb.dev/tbhbdev/factory/api/internal/adapters/database"
)

type signInStub struct {
	fakeDatabase
	saved                  database.NewSession
	tokenReply, membership string
	membershipStatus       int
}

func (s *signInStub) SaveSession(_ context.Context, data database.NewSession) (string, error) {
	s.saved = data
	return "local-user", nil
}

func (s *signInStub) RoundTrip(req *http.Request) (*http.Response, error) {
	if req.Body != nil {
		_ = req.Body.Close()
	}
	status, body := http.StatusOK, s.tokenReply
	switch req.URL.Path {
	case "/login/oauth/access_token":
	case "/user":
		body = `{"id":123,"login":"member"}`
	case "/user/memberships/orgs/example":
		status, body = s.membershipStatus, s.membership
	default:
		return nil, fmt.Errorf("unexpected GitHub path %s", req.URL.Path)
	}
	return &http.Response{StatusCode: status, Body: io.NopCloser(strings.NewReader(body))}, nil
}

func TestCreateSession(t *testing.T) {
	t.Parallel()
	keyFile := filepath.Join(t.TempDir(), "keys")
	if err := os.WriteFile(keyFile, []byte("current:"+strings.Repeat("aa", 32)), 0o600); err != nil {
		t.Fatal(err)
	}
	keys, err := session.LoadKeys(keyFile)
	if err != nil {
		t.Fatal(err)
	}
	const token = "test.bff-web.web"
	callers := callerTokens{environment: "test", digests: map[string][sha256.Size]byte{"bff-web": sha256.Sum256([]byte(token))}}
	const pair = `{"access_token":"github-access","expires_in":3600,"refresh_token":"github-refresh","refresh_token_expires_in":7200}`
	for _, tc := range []struct {
		tokenReply, membership, want string
		auth                         bool
		memberStatus, status         int
	}{
		{"", "", "Unauthorized", false, 0, 401},
		{`{"error":"bad_verification_code"}`, "", "bad_code", true, 0, 400},
		{`{"error":"incorrect_client_credentials"}`, "", "client_credentials", true, 0, 502},
		{pair, `{"state":"pending"}`, "not_a_member", true, 200, 403},
		{pair, `{}`, "not_a_member", true, 404, 403},
		{pair, `{"state":"active"}`, "local-user", true, 200, 201},
	} {
		stub := &signInStub{tokenReply: tc.tokenReply, membership: tc.membership, membershipStatus: tc.memberStatus}
		handler := newServer(t.Context(), callers, api{
			signIn:   SignIn{Org: "example", ClientID: "app", ClientSecret: "secret", Keys: keys},
			sessions: stub, githubTransport: stub,
		}).Handler
		req := httptest.NewRequest(http.MethodPost, "/v1/sessions", strings.NewReader(
			`{"provider":"github","code":"code","verifier":"proof","redirect_uri":"https://factory.example/auth/callback/github"}`,
		))
		if tc.auth {
			req.Header.Set("Authorization", "Bearer "+token)
		}
		rec := httptest.NewRecorder()
		handler.ServeHTTP(rec, req)
		if body := rec.Body.String(); rec.Code != tc.status || !strings.Contains(body, tc.want) || strings.Contains(body, "github-access") {
			t.Errorf("response = %d %s, want %d and %q", rec.Code, body, tc.status, tc.want)
		}
		if (stub.saved.ID != "") != (tc.status == 201) {
			t.Errorf("unexpected store result for status %d", tc.status)
		}
	}
}
