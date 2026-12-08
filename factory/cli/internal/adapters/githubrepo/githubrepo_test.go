// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package githubrepo_test

import (
	"context"
	"crypto/x509"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/githubrepo"
)

var errBoom = errors.New("boom")

type rig struct {
	server   *httptest.Server
	client   *githubrepo.Client
	requests []*http.Request
	reserved int
}

func newRig(t *testing.T, handler http.HandlerFunc) *rig {
	t.Helper()

	srv := new(rig)
	srv.server = httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		srv.requests = append(srv.requests, r)
		handler(w, r)
	}))
	t.Cleanup(srv.server.Close)

	pool := x509.NewCertPool()
	pool.AddCert(srv.server.Certificate())
	srv.client = srv.build(t, pool)

	return srv
}

func (r *rig) build(t *testing.T, pool *x509.CertPool) *githubrepo.Client {
	t.Helper()

	return mustNew(t, r.server.URL, pool,
		func(context.Context) error {
			r.reserved++

			return nil
		},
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

		_, err := io.WriteString(w, body)
		if err != nil {
			panic(err)
		}
	}
}

func TestRepositoryProjectsResponse(t *testing.T) {
	t.Parallel()

	body := `{"full_name":"o/n","default_branch":"main","private":true,"archived":true,"id":7}`
	srv := newRig(t, status(http.StatusOK, body))

	info, err := srv.client.Repository(t.Context(), "o", "n")
	if err != nil {
		t.Fatal(err)
	}

	if info.FullName != "o/n" || info.DefaultBranch != "main" || !info.Private || !info.Archived {
		t.Fatalf("info = %+v", info)
	}

	req := srv.requests[0]
	if req.Method != http.MethodGet || req.URL.Path != "/repos/o/n" || req.Header.Get("Authorization") != "Bearer tok" {
		t.Fatalf("request = %s %s auth=%q", req.Method, req.URL.Path, req.Header.Get("Authorization"))
	}

	if srv.reserved != 1 {
		t.Fatalf("reserved = %d, want 1", srv.reserved)
	}
}

func TestRepositoryFailsSafely(t *testing.T) {
	t.Parallel()

	redirect := func(w http.ResponseWriter, r *http.Request) {
		http.Redirect(w, r, "/elsewhere", http.StatusFound)
	}
	tests := []struct {
		handler http.HandlerFunc
		want    error
		name    string
	}{
		{status(http.StatusUnauthorized, `{}`), githubrepo.ErrUnauthorized, "401"},
		{status(http.StatusForbidden, `{}`), githubrepo.ErrForbidden, "403"},
		{status(http.StatusNotFound, `{}`), githubrepo.ErrNotFound, "404"},
		{status(http.StatusInternalServerError, `{}`), githubrepo.ErrUnexpected, "500"},
		{redirect, githubrepo.ErrUnexpected, "redirect"},
		{status(http.StatusOK, `{"full_name":`), githubrepo.ErrMalformed, "truncated json"},
		{status(http.StatusOK, `{}`), githubrepo.ErrMalformed, "no full_name"},
	}

	for _, tcase := range tests {
		t.Run(tcase.name, func(t *testing.T) {
			t.Parallel()

			srv := newRig(t, tcase.handler)

			_, err := srv.client.Repository(t.Context(), "o", "n")
			if !errors.Is(err, tcase.want) {
				t.Fatalf("error = %v, want %v", err, tcase.want)
			}

			if len(srv.requests) != 1 || srv.reserved != 1 {
				t.Fatalf("requests = %d reserved = %d, want 1 and 1", len(srv.requests), srv.reserved)
			}
		})
	}
}

func TestRepositoryRefusesBadCertificateAndExpiredDeadline(t *testing.T) {
	t.Parallel()

	srv := newRig(t, status(http.StatusOK, `{"full_name":"o/n"}`))
	other := srv.build(t, x509.NewCertPool())

	_, err := other.Repository(t.Context(), "o", "n")
	if err == nil || len(srv.requests) != 0 {
		t.Fatalf("untrusted certificate: err = %v, requests = %d", err, len(srv.requests))
	}

	ctx, cancel := context.WithDeadline(t.Context(), time.Now().Add(-time.Second))
	defer cancel()

	srv.reserved = 0

	_, err = srv.client.Repository(ctx, "o", "n")
	if !errors.Is(err, context.DeadlineExceeded) || srv.reserved != 0 {
		t.Fatalf("expired deadline: err = %v, reserved = %d", err, srv.reserved)
	}
}

func TestNewAndPolicyErrors(t *testing.T) {
	t.Parallel()

	_, err := githubrepo.New("https://x/", nil, nil, nil)
	if !errors.Is(err, githubrepo.ErrNoPool) {
		t.Fatalf("nil pool error = %v", err)
	}

	for _, origin := range []string{"http://x/", "::", "https:///"} {
		_, err = githubrepo.New(origin, x509.NewCertPool(), nil, nil)
		if err == nil {
			t.Fatalf("origin %q accepted", origin)
		}
	}

	srv := newRig(t, status(http.StatusOK, `{"full_name":"o/n"}`))
	reserveFail := mustNew(t, srv.server.URL+"/", x509.NewCertPool(),
		func(context.Context) error { return errBoom }, nil)
	tokenFail := mustNew(t, srv.server.URL, x509.NewCertPool(),
		func(context.Context) error { return nil },
		func(context.Context) (string, error) { return "", errBoom })

	for _, client := range []*githubrepo.Client{reserveFail, tokenFail} {
		_, err = client.Repository(t.Context(), "o", "n")
		if !errors.Is(err, errBoom) {
			t.Fatalf("error = %v, want boom", err)
		}
	}
}
