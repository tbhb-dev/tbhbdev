// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package github_test

import (
	"context"
	"crypto/x509"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"
	"testing/synctest"
	"time"

	gogithub "github.com/google/go-github/v93/github"

	"go.tbhb.dev/tbhbdev/factory/support/github"
)

var errDenied = errors.New("quota denied")

type fixture struct {
	auth     atomic.Value
	cfg      github.Config
	requests atomic.Int64
	reserved atomic.Int64
}

// newFixture starts a TLS server that answers with status and returns a config that trusts it.
func newFixture(t *testing.T, status int, reserve func(context.Context) error) *fixture {
	t.Helper()

	fix := new(fixture)

	srv := httptest.NewTLSServer(http.HandlerFunc(func(resp http.ResponseWriter, req *http.Request) {
		fix.requests.Add(1)
		fix.auth.Store(req.Header.Get("Authorization"))
		resp.Header().Set("Content-Type", "application/json")
		resp.WriteHeader(status)

		_, err := resp.Write([]byte(`{"data":{}}`))
		if err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(srv.Close)

	pool := x509.NewCertPool()
	pool.AddCert(srv.Certificate())

	fix.cfg = github.Config{
		Origin:    srv.URL,
		Roots:     pool,
		Transport: nil,
		Token:     func(context.Context) (string, error) { return "tok", nil },
		Reserve: func(ctx context.Context) error {
			fix.reserved.Add(1)

			return reserve(ctx)
		},
		Timeout:    10 * time.Second,
		MaxRetries: 2,
	}

	return fix
}

func mustNew(t *testing.T, cfg github.Config) *gogithub.Client {
	t.Helper()

	clients, err := github.New(cfg)
	if err == nil && clients != nil {
		return clients
	}

	t.Fatalf("New() = %v, %v", clients, err)

	return new(gogithub.Client)
}

func allow(context.Context) error { return nil }

func deny(context.Context) error { return errDenied }

func TestNewRejectsUnsafeConfig(t *testing.T) {
	t.Parallel()

	good := newFixture(t, http.StatusOK, allow).cfg

	cases := map[string]func(*github.Config){
		"plain http origin": func(c *github.Config) { c.Origin = "http://api.github.com" },
		"no host":           func(c *github.Config) { c.Origin = "https://" },
		"no reservation":    func(c *github.Config) { c.Reserve = nil },
		"no token source":   func(c *github.Config) { c.Token = nil },
		"no deadline":       func(c *github.Config) { c.Timeout = 0 },
		"negative retries":  func(c *github.Config) { c.MaxRetries = -1 },
	}

	for name, mutate := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			cfg := good
			mutate(&cfg)

			_, err := github.New(cfg)
			if !errors.Is(err, github.ErrInvalidConfig) {
				t.Fatalf("New() error = %v, want github.ErrInvalidConfig", err)
			}
		})
	}
}

func TestRequestWithoutReservationNeverLeaves(t *testing.T) {
	t.Parallel()

	fix := newFixture(t, http.StatusOK, deny)

	clients := mustNew(t, fix.cfg)

	_, _, err := clients.Repositories.Get(t.Context(), "o", "r")
	if !errors.Is(err, errDenied) {
		t.Fatalf("REST error = %v, want quota denial", err)
	}

	if got := fix.requests.Load(); got != 0 {
		t.Fatalf("server saw %d requests, want 0", got)
	}
}

func TestAllowedRequestCarriesToken(t *testing.T) {
	t.Parallel()

	fix := newFixture(t, http.StatusOK, allow)

	clients := mustNew(t, fix.cfg)

	_, _, err := clients.Repositories.Get(t.Context(), "o", "r")
	if err != nil {
		t.Fatal(err)
	}

	if got, want := fix.requests.Load(), int64(1); got != want {
		t.Fatalf("server saw %d requests, want %d", got, want)
	}

	if got := fix.auth.Load(); got != "Bearer tok" {
		t.Fatalf("Authorization = %v, want bearer token", got)
	}
}

type canned struct{ seen atomic.Value }

func (c *canned) RoundTrip(req *http.Request) (*http.Response, error) {
	c.seen.Store(req.Header.Get("Authorization"))

	rec := httptest.NewRecorder()
	rec.Header().Set("Content-Type", "application/json")

	_, err := rec.WriteString(`{}`)
	if err != nil {
		return nil, fmt.Errorf("write canned body: %w", err)
	}

	resp := rec.Result()
	resp.Request = req

	return resp, nil
}

func TestSuppliedTransportCarriesTokenAndReserves(t *testing.T) {
	t.Parallel()

	fix := newFixture(t, http.StatusOK, allow)
	fix.cfg.Roots = nil

	base := new(canned)
	fix.cfg.Transport = base

	clients := mustNew(t, fix.cfg)

	_, _, err := clients.Repositories.Get(t.Context(), "o", "r")
	if err != nil {
		t.Fatal(err)
	}

	if got := base.seen.Load(); got != "Bearer tok" {
		t.Fatalf("Authorization = %v, want bearer token", got)
	}

	if got, want := fix.reserved.Load(), int64(1); got != want || fix.requests.Load() != 0 {
		t.Fatalf("reserved %d, server saw %d", got, fix.requests.Load())
	}
}

func TestRetriesStayWithinLimitAndEachReserves(t *testing.T) {
	t.Parallel()

	fix := newFixture(t, http.StatusServiceUnavailable, allow)

	clients := mustNew(t, fix.cfg)

	_, _, err := clients.Repositories.Get(t.Context(), "o", "r")
	if err == nil {
		t.Fatal("Get() succeeded against a failing server")
	}

	want := int64(fix.cfg.MaxRetries) + 1
	if got := fix.requests.Load(); got != want {
		t.Fatalf("server saw %d requests, want %d", got, want)
	}

	if got := fix.reserved.Load(); got != want {
		t.Fatalf("reserved %d times, want %d", got, want)
	}
}

// hang never answers until the request is cancelled.
type hang struct{}

func (hang) RoundTrip(req *http.Request) (*http.Response, error) {
	<-req.Context().Done()

	return nil, fmt.Errorf("silent server: %w", req.Context().Err())
}

func TestSilentServerFailsWithinDeadline(t *testing.T) {
	t.Parallel()

	synctest.Test(t, func(t *testing.T) {
		cfg := github.Config{
			Roots:      nil,
			Transport:  nil,
			Origin:     "https://api.example.test",
			Token:      func(context.Context) (string, error) { return "tok", nil },
			Reserve:    allow,
			Timeout:    5 * time.Second,
			MaxRetries: 2,
		}
		client := github.HTTPClient(cfg, hang{})

		req, err := http.NewRequestWithContext(t.Context(), http.MethodGet, cfg.Origin, nil)
		if err != nil {
			t.Fatal(err)
		}

		start := time.Now()

		resp, err := client.Do(req)
		if err == nil {
			closeErr := resp.Body.Close()

			t.Fatalf("Do() succeeded against a silent server (close: %v)", closeErr)
		}

		if elapsed := time.Since(start); elapsed > cfg.Timeout {
			t.Fatalf("Do() took %v, want at most %v", elapsed, cfg.Timeout)
		}
	})
}
