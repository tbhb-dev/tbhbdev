// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package github_test

import (
	"context"
	"crypto/x509"
	"errors"
	"fmt"
	"io"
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

const bearerToken = "Bearer tok"

type fixture struct {
	auth     atomic.Value
	target   atomic.Value
	cfg      github.Config
	requests atomic.Int64
	reserved atomic.Int64
}

// Synthetic response for the journal's project field update, with IDs scrubbed.
const projectFieldResponse = `{"data":{"updateProjectV2ItemFieldValue":{"projectV2Item":{"id":"item-node"}}}}`

const projectFieldMutation = `mutation($input: UpdateProjectV2ItemFieldValueInput!) {
	updateProjectV2ItemFieldValue(input: $input) { projectV2Item { id } }
}`

// newFixture starts a TLS server that answers with status and returns a config that trusts it.
func newFixture(t *testing.T, status int, reserve func(context.Context) error) *fixture {
	t.Helper()

	fix := new(fixture)

	srv := httptest.NewTLSServer(http.HandlerFunc(func(resp http.ResponseWriter, req *http.Request) {
		fix.requests.Add(1)
		fix.auth.Store(req.Header.Get("Authorization"))
		fix.target.Store(req.Method + " " + req.URL.RequestURI())
		resp.Header().Set("Content-Type", "application/json")
		resp.WriteHeader(status)

		_, err := resp.Write([]byte(projectFieldResponse))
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

	clients, err := github.NewReader(cfg)
	if err == nil && clients != nil {
		return clients
	}

	t.Fatalf("NewReader() = %v, %v", clients, err)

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

	if got := fix.auth.Load(); got != bearerToken {
		t.Fatalf("Authorization = %v, want bearer token", got)
	}
}

func TestRESTReaderRefusesWrite(t *testing.T) {
	t.Parallel()

	fix := newFixture(t, http.StatusOK, allow)
	reader := mustNew(t, fix.cfg)

	var issue gogithub.CreateIssueRequest

	issue.Title = "title"

	_, _, err := reader.Issues.Create(t.Context(), "o", "r", issue)
	if !errors.Is(err, github.ErrRequestNotAllowed) {
		t.Fatalf("Create() = %v, want request refused", err)
	}

	if fix.requests.Load() != 0 || fix.reserved.Load() != 0 {
		t.Fatal("REST reader reserved quota or sent a write")
	}
}

func updateProjectField(ctx context.Context, cfg github.Config) (string, error) {
	client, err := github.NewGraphQL(cfg)
	if err != nil {
		return "", fmt.Errorf("create GraphQL client: %w", err)
	}

	var operation struct {
		UpdateProjectV2ItemFieldValue struct {
			ProjectV2Item struct{ ID string }
		}
	}

	request := github.GraphQLRequest{
		Query: projectFieldMutation,
		Variables: map[string]any{
			"input": map[string]any{
				"projectId": "project-node",
				"itemId":    "item-node",
				"fieldId":   "field-node",
				"value":     map[string]string{"text": "example"},
			},
		},
	}

	err = client.Do(ctx, request, &operation)
	if err != nil {
		return "", fmt.Errorf("update project field: %w", err)
	}

	return operation.UpdateProjectV2ItemFieldValue.ProjectV2Item.ID, nil
}

func TestGraphQLReservesQuotaBeforeSendingToken(t *testing.T) {
	t.Parallel()

	var allowed atomic.Bool

	fix := newFixture(t, http.StatusOK, func(context.Context) error {
		if allowed.Swap(false) {
			return nil
		}

		return errDenied
	})

	_, err := updateProjectField(t.Context(), fix.cfg)
	if !errors.Is(err, errDenied) || fix.requests.Load() != 0 {
		t.Fatalf("mutation with no quota: error %v, requests %d", err, fix.requests.Load())
	}

	allowed.Store(true)

	id, err := updateProjectField(t.Context(), fix.cfg)
	if err != nil || id != "item-node" {
		t.Fatalf("mutation = %q, %v", id, err)
	}

	if fix.requests.Load() != 1 || fix.reserved.Load() != 2 {
		t.Fatalf("requests = %d, reservations = %d", fix.requests.Load(), fix.reserved.Load())
	}

	if fix.auth.Load() != bearerToken || fix.target.Load() != "POST /graphql" {
		t.Fatalf("expected authorized POST /graphql, got %v", fix.target.Load())
	}
}

func TestGraphQLDoesNotReplayMutation(t *testing.T) {
	t.Parallel()

	fix := newFixture(t, http.StatusServiceUnavailable, allow)

	_, err := updateProjectField(t.Context(), fix.cfg)
	if !errors.Is(err, github.ErrGraphQLResponse) || fix.requests.Load() != 1 || fix.reserved.Load() != 1 {
		t.Fatalf("mutation error = %v, requests = %d, reservations = %d", err, fix.requests.Load(), fix.reserved.Load())
	}
}

type canned struct{ seen atomic.Value }

func (c *canned) RoundTrip(req *http.Request) (*http.Response, error) {
	c.seen.Store(req.Header.Get("Authorization"))

	rec := httptest.NewRecorder()
	rec.Header().Set("Content-Type", "application/json")

	_, err := rec.WriteString(`{
		"data": {"updateProjectV2ItemFieldValue": {"projectV2Item": {"id": "item-node"}}},
		"errors": [{"message": "invalid field value"}]
	}`)
	if err != nil {
		return nil, fmt.Errorf("write canned body: %w", err)
	}

	resp := rec.Result()
	resp.Request = req

	return resp, nil
}

func TestGraphQLRejectsPartialResponse(t *testing.T) {
	t.Parallel()

	fix := newFixture(t, http.StatusOK, allow)
	fix.cfg.Transport = new(canned)

	id, err := updateProjectField(t.Context(), fix.cfg)
	if !errors.Is(err, github.ErrGraphQLResponse) || id != "" {
		t.Fatalf("mutation = %q, %v, want a GraphQL error", id, err)
	}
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

	if got := base.seen.Load(); got != bearerToken {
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

// hang sends the response headers, then stalls the body until the request is cancelled.
type hang struct{}

func (hang) RoundTrip(req *http.Request) (*http.Response, error) {
	body, writer := io.Pipe()

	go func() {
		<-req.Context().Done()
		_ = writer.CloseWithError(req.Context().Err())
	}()

	resp := new(http.Response)
	resp.StatusCode = http.StatusOK
	resp.Body = body
	resp.Request = req

	return resp, nil
}

func TestStalledBodyHonorsDeadline(t *testing.T) {
	t.Parallel()

	requests := map[string]func(*testing.T, github.Config) error{
		"REST": func(t *testing.T, cfg github.Config) error {
			t.Helper()

			client := mustNew(t, cfg)

			_, _, err := client.Repositories.Get(t.Context(), "o", "r")
			if err != nil {
				return fmt.Errorf("get repository: %w", err)
			}

			return nil
		},
		"GraphQL": func(t *testing.T, cfg github.Config) error {
			t.Helper()

			_, err := updateProjectField(t.Context(), cfg)

			return err
		},
	}

	for name, request := range requests {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			synctest.Test(t, func(t *testing.T) {
				cfg := github.Config{
					Roots:      nil,
					Transport:  hang{},
					Origin:     "https://api.example.test",
					Token:      func(context.Context) (string, error) { return "tok", nil },
					Reserve:    allow,
					Timeout:    5 * time.Second,
					MaxRetries: 2,
				}
				start := time.Now()

				err := request(t, cfg)
				if !errors.Is(err, context.DeadlineExceeded) || time.Since(start) != cfg.Timeout {
					t.Fatalf(
						"request took %v and returned %v, want deadline at %v",
						time.Since(start),
						err,
						cfg.Timeout,
					)
				}
			})
		})
	}
}
