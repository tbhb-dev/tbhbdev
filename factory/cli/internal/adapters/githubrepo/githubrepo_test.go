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
	server      *httptest.Server
	client      *githubrepo.Client
	reserveErr  error
	tokenErr    error
	requests    []*http.Request
	reserved    int
}

func newRig(t *testing.T, code int, body string) *rig {
	t.Helper()

	srv := new(rig)
	srv.server = httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		srv.requests = append(srv.requests, r)

		if code == http.StatusFound {
			http.Redirect(w, r, "/elsewhere", code)

			return
		}

		w.WriteHeader(code)

		_, err := io.WriteString(w, body)
		if err != nil {
			panic(err)
		}
	}))
	t.Cleanup(srv.server.Close)

	pool := x509.NewCertPool()
	pool.AddCert(srv.server.Certificate())
	srv.client = srv.build(pool)

	return srv
}

func (r *rig) build(pool *x509.CertPool) *githubrepo.Client {
	client, err := githubrepo.New(r.server.URL, pool,
		func(context.Context) error {
			r.reserved++

			return r.reserveErr
		},
		func(context.Context) (string, error) { return "tok", r.tokenErr })
	if err != nil {
		panic(err)
	}

	return client
}

func TestRepositoryProjectsResponse(t *testing.T) {
	t.Parallel()

	srv := newRig(t, http.StatusOK, `{"full_name":"o/n","default_branch":"main","private":true,"archived":true,"id":7}`)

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

	tests := map[string]struct {
		want error
		body string
		code int
	}{
		"401":            {githubrepo.ErrUnauthorized, `{}`, http.StatusUnauthorized},
		"403":            {githubrepo.ErrForbidden, `{}`, http.StatusForbidden},
		"404":            {githubrepo.ErrNotFound, `{}`, http.StatusNotFound},
		"redirect":       {githubrepo.ErrUnexpected, ``, http.StatusFound},
		"truncated json": {githubrepo.ErrMalformed, `{"full_name":`, http.StatusOK},
		"no full_name":   {githubrepo.ErrMalformed, `{}`, http.StatusOK},
	}

	for name, tcase := range tests {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			srv := newRig(t, tcase.code, tcase.body)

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

func TestRepositoryRefusesBeforeSending(t *testing.T) {
	t.Parallel()

	srv := newRig(t, http.StatusOK, `{"full_name":"o/n"}`)
	expired, cancel := context.WithDeadline(t.Context(), time.Now().Add(-time.Second))

	defer cancel()

	srv.reserveErr = errBoom
	_, reserveErr := srv.client.Repository(t.Context(), "o", "n")
	srv.reserveErr, srv.tokenErr = nil, errBoom
	_, tokenErr := srv.client.Repository(t.Context(), "o", "n")
	srv.tokenErr, srv.reserved = nil, 0
	_, deadlineErr := srv.client.Repository(expired, "o", "n")
	_, certErr := srv.build(x509.NewCertPool()).Repository(t.Context(), "o", "n")

	if !errors.Is(reserveErr, errBoom) || !errors.Is(tokenErr, errBoom) || !errors.Is(deadlineErr, context.DeadlineExceeded) {
		t.Fatalf("errors = %v, %v, %v", reserveErr, tokenErr, deadlineErr)
	}

	if certErr == nil || len(srv.requests) != 0 || srv.reserved != 1 {
		t.Fatalf("untrusted cert: err = %v, requests = %d, reserved = %d", certErr, len(srv.requests), srv.reserved)
	}
}

func TestNewRejectsUnpinnedClients(t *testing.T) {
	t.Parallel()

	_, err := githubrepo.New("https://x/", nil, nil, nil)
	if !errors.Is(err, githubrepo.ErrNoPool) {
		t.Fatalf("nil pool error = %v", err)
	}

	_, err = githubrepo.New("http://x/", x509.NewCertPool(), nil, nil)
	if !errors.Is(err, githubrepo.ErrBadOrigin) {
		t.Fatalf("http origin error = %v", err)
	}
}
