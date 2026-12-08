// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package githubrepo_test

import (
	"context"
	"crypto/x509"
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/githubrepo"
)

type rig struct {
	server   *httptest.Server
	client   *githubrepo.Client
	requests []*http.Request
	reserved int
}

func newRig(t *testing.T, handler http.HandlerFunc) *rig {
	t.Helper()

	rg := &rig{}
	rg.server = httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		rg.requests = append(rg.requests, r)
		handler(w, r)
	}))
	t.Cleanup(rg.server.Close)

	pool := x509.NewCertPool()
	pool.AddCert(rg.server.Certificate())
	rg.client = rg.build(t, pool)

	return rg
}

func (rg *rig) build(t *testing.T, pool *x509.CertPool) *githubrepo.Client {
	t.Helper()

	return mustNew(t, rg.server.URL, pool,
		func(context.Context) error { rg.reserved++; return nil },
		func(context.Context) (string, error) { return "tok", nil })
}

func mustNew(
	t *testing.T,
	origin string,
	pool *x509.CertPool,
	reserve func(context.Context) error,
	token func(context.Context) (string, error),
) *githubrepo.Client {
	t.Helper()

	client, err := githubrepo.New(origin, pool, reserve, token)
	if err != nil {
		panic(err)
	}

	return client
}

func status(code int, body string) http.HandlerFunc {
	return func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(code)
		_, _ = w.Write([]byte(body))
	}
}

func TestRepositoryProjectsResponse(t *testing.T) {
	rg := newRig(t, status(200, `{"full_name":"o/n","default_branch":"main","private":true,"archived":true,"id":7}`))

	info, err := rg.client.Repository(t.Context(), "o", "n")
	if err != nil {
		t.Fatal(err)
	}

	if info.FullName != "o/n" || info.DefaultBranch != "main" || !info.Private || !info.Archived {
		t.Fatalf("info = %+v", info)
	}

	req := rg.requests[0]
	if req.Method != http.MethodGet || req.URL.Path != "/repos/o/n" || req.Header.Get("Authorization") != "Bearer tok" {
		t.Fatalf("request = %s %s auth=%q", req.Method, req.URL.Path, req.Header.Get("Authorization"))
	}

	if rg.reserved != 1 {
		t.Fatalf("reserved = %d, want 1", rg.reserved)
	}
}

func TestRepositoryFailsSafely(t *testing.T) {
	redirect := func(w http.ResponseWriter, r *http.Request) {
		http.Redirect(w, r, "/elsewhere", http.StatusFound)
	}
	tests := []struct {
		handler http.HandlerFunc
		want    error
		name    string
	}{
		{status(401, `{}`), githubrepo.ErrUnauthorized, "401"},
		{status(403, `{}`), githubrepo.ErrForbidden, "403"},
		{status(404, `{}`), githubrepo.ErrNotFound, "404"},
		{status(500, `{}`), githubrepo.ErrUnexpected, "500"},
		{redirect, githubrepo.ErrUnexpected, "redirect"},
		{status(200, `{"full_name":`), githubrepo.ErrMalformed, "truncated json"},
		{status(200, `{}`), githubrepo.ErrMalformed, "no full_name"},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			rg := newRig(t, tt.handler)

			if _, err := rg.client.Repository(t.Context(), "o", "n"); !errors.Is(err, tt.want) {
				t.Fatalf("error = %v, want %v", err, tt.want)
			}

			if len(rg.requests) != 1 || rg.reserved != 1 {
				t.Fatalf("requests = %d reserved = %d, want 1 and 1", len(rg.requests), rg.reserved)
			}
		})
	}
}

func TestRepositoryRefusesBadCertificateAndExpiredDeadline(t *testing.T) {
	rg := newRig(t, status(200, `{"full_name":"o/n"}`))
	other := rg.build(t, x509.NewCertPool())

	if _, err := other.Repository(t.Context(), "o", "n"); err == nil || len(rg.requests) != 0 {
		t.Fatalf("untrusted certificate: err = %v, requests = %d", err, len(rg.requests))
	}

	ctx, cancel := context.WithDeadline(t.Context(), time.Now().Add(-time.Second))
	defer cancel()

	rg.reserved = 0
	if _, err := rg.client.Repository(ctx, "o", "n"); !errors.Is(err, context.DeadlineExceeded) || rg.reserved != 0 {
		t.Fatalf("expired deadline: err = %v, reserved = %d", err, rg.reserved)
	}
}

func TestNewAndPolicyErrors(t *testing.T) {
	if _, err := githubrepo.New("https://x/", nil, nil, nil); !errors.Is(err, githubrepo.ErrNoPool) {
		t.Fatalf("nil pool error = %v", err)
	}

	for _, origin := range []string{"http://x/", "::", "https:///"} {
		if _, err := githubrepo.New(origin, x509.NewCertPool(), nil, nil); err == nil {
			t.Fatalf("origin %q accepted", origin)
		}
	}

	rg := newRig(t, status(200, `{"full_name":"o/n"}`))
	boom := errors.New("boom")
	reserveFail := mustNew(t, rg.server.URL+"/", x509.NewCertPool(),
		func(context.Context) error { return boom }, nil)
	tokenFail := mustNew(t, rg.server.URL, x509.NewCertPool(),
		func(context.Context) error { return nil },
		func(context.Context) (string, error) { return "", boom })

	for _, client := range []*githubrepo.Client{reserveFail, tokenFail} {
		if _, err := client.Repository(t.Context(), "o", "n"); !errors.Is(err, boom) {
			t.Fatalf("error = %v, want boom", err)
		}
	}
}
