// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package githubcontent_test

import (
	"context"
	"crypto/x509"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/githubcontent"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/contentports"
)

const issuePath = "/repos/o/n/issues/7"

// rig is a local HTTPS server that plays GitHub. Each read of the issue returns the next body.
type rig struct {
	client *githubcontent.Client
	sent   map[string]string
	reads  []string
	mu     sync.Mutex
}

func newRig(t *testing.T, code int, reads ...string) *rig {
	t.Helper()

	srv := &rig{client: nil, sent: map[string]string{}, reads: reads, mu: sync.Mutex{}}
	server := httptest.NewTLSServer(http.HandlerFunc(func(out http.ResponseWriter, req *http.Request) {
		srv.mu.Lock()
		defer srv.mu.Unlock()

		reply := `{"number":7,"html_url":"https://example.test/o/n/issues/7","private":true}`

		switch {
		case code != http.StatusOK:
			out.WriteHeader(code)
		case req.Method == http.MethodGet && req.URL.Path == issuePath:
			reply = srv.reads[0]
			srv.reads = srv.reads[1:]
		case req.Method != http.MethodGet:
			raw, err := io.ReadAll(req.Body)
			if err != nil {
				panic(err)
			}

			srv.sent[req.Method+" "+req.URL.Path] = string(raw)
		}

		_, err := io.WriteString(out, reply)
		if err != nil {
			panic(err)
		}
	}))
	t.Cleanup(server.Close)

	pool := x509.NewCertPool()
	pool.AddCert(server.Certificate())

	client, err := githubcontent.New(server.URL, pool,
		func(context.Context) error { return nil },
		func(context.Context) (string, error) { return "tok", nil })
	if err != nil {
		t.Fatal(err)
	}

	srv.client = client

	return srv
}

func issue(title, version string) string {
	return `{"title":"` + title + `","body":"b","state":"open","labels":[{"name":"x"}],"version":` + version + `}`
}

func TestCreateSendsTheIssue(t *testing.T) {
	t.Parallel()

	srv := newRig(t, http.StatusOK)

	got, err := srv.client.Write(t.Context(), contentports.Payload{
		Title: "t",
		Body:  "body",
		Ref:   contentports.Ref{Owner: "o", Repo: "n", Number: 0},
		Seen:  [32]byte{},
	})
	if err != nil {
		t.Fatal(err)
	}

	var sent map[string]string

	err = json.Unmarshal([]byte(srv.sent["POST /repos/o/n/issues"]), &sent)
	if err != nil || sent["title"] != "t" || sent["body"] != "body" || got.Number != 7 {
		t.Fatalf("sent = %v (%v), result = %+v", sent, err, got)
	}
}

// update reads the target, then writes a new title against the snapshot it read.
func update(t *testing.T, srv *rig) (contentports.Target, error) {
	t.Helper()

	ref := contentports.Ref{Owner: "o", Repo: "n", Number: 7}

	target, err := srv.client.Target(t.Context(), ref)
	if err != nil {
		t.Fatal(err)
	}

	payload := contentports.Payload{Title: "new", Body: "b", Ref: ref, Seen: target.Snapshot}

	_, err = srv.client.Write(t.Context(), payload)
	if err != nil {
		return target, fmt.Errorf("update: %w", err)
	}

	return target, nil
}

func TestUpdateWritesWhenTheIssueIsUnchanged(t *testing.T) {
	t.Parallel()

	srv := newRig(t, http.StatusOK, issue("old", "3"), issue("old", "3"))

	target, err := update(t, srv)
	if err != nil || !target.Exists || target.Version != 3 || !target.Private {
		t.Fatalf("target = %+v, err = %v", target, err)
	}

	if srv.sent["PATCH "+issuePath] == "" {
		t.Fatalf("sent = %v, want a PATCH", srv.sent)
	}
}

func TestUpdateRefusesAStaleTarget(t *testing.T) {
	t.Parallel()

	srv := newRig(t, http.StatusOK, issue("old", "3"), issue("edited meanwhile", "4"))

	_, err := update(t, srv)

	var failure *contentports.Error
	if !errors.As(err, &failure) || failure.Code != contentports.CodeStale || !errors.Is(err, githubcontent.ErrMoved) {
		t.Fatalf("err = %v, want a content.stale refusal", err)
	}

	if len(srv.sent) != 0 {
		t.Fatalf("a stale write sent %v", srv.sent)
	}
}

func TestAuthFailureCarriesTheAuthCode(t *testing.T) {
	t.Parallel()

	srv := newRig(t, http.StatusUnauthorized)

	_, err := srv.client.Target(t.Context(), contentports.Ref{Owner: "o", Repo: "n", Number: 7})

	var failure *contentports.Error
	if !errors.As(err, &failure) || failure.Code != contentports.CodeAuth {
		t.Fatalf("err = %v, want content.auth", err)
	}
}

func TestNewRejectsUnpinnedClients(t *testing.T) {
	t.Parallel()

	_, noPool := githubcontent.New("https://x/", nil, nil, nil)
	_, noTLS := githubcontent.New("http://x/", x509.NewCertPool(), nil, nil)

	if !errors.Is(noPool, githubcontent.ErrUnpinned) || !errors.Is(noTLS, githubcontent.ErrUnpinned) {
		t.Fatalf("errors = %v, %v", noPool, noTLS)
	}
}
