// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package githubcontent_test

import (
	"context"
	"crypto/x509"
	"encoding/json"
	"errors"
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
	mu     sync.Mutex
	reads  []string
	sent   map[string]string
}

func newRig(t *testing.T, code int, reads ...string) *rig {
	t.Helper()

	srv := &rig{reads: reads, sent: map[string]string{}}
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
			raw, _ := io.ReadAll(req.Body)
			srv.sent[req.Method+" "+req.URL.Path] = string(raw)
			out.WriteHeader(http.StatusOK)
		}

		_, _ = io.WriteString(out, reply)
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
		Ref: contentports.Ref{Owner: "o", Repo: "n"}, Title: "t", Body: "body",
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

func TestUpdateWritesWhenTheIssueIsUnchanged(t *testing.T) {
	t.Parallel()

	srv := newRig(t, http.StatusOK, issue("old", "3"), issue("old", "3"))
	ref := contentports.Ref{Owner: "o", Repo: "n", Number: 7}

	target, err := srv.client.Target(t.Context(), ref)
	if err != nil || !target.Exists || target.Version != 3 || !target.Private {
		t.Fatalf("target = %+v, err = %v", target, err)
	}

	_, err = srv.client.Write(t.Context(), contentports.Payload{Ref: ref, Title: "new", Body: "b", Seen: target.Snapshot})
	if err != nil || srv.sent["PATCH "+issuePath] == "" {
		t.Fatalf("err = %v, sent = %v", err, srv.sent)
	}
}

func TestUpdateRefusesAStaleTarget(t *testing.T) {
	t.Parallel()

	srv := newRig(t, http.StatusOK, issue("old", "3"), issue("edited meanwhile", "4"))
	ref := contentports.Ref{Owner: "o", Repo: "n", Number: 7}

	target, err := srv.client.Target(t.Context(), ref)
	if err != nil {
		t.Fatal(err)
	}

	_, err = srv.client.Write(t.Context(), contentports.Payload{Ref: ref, Title: "new", Body: "b", Seen: target.Snapshot})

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
