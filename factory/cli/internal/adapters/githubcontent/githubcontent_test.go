// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package githubcontent_test

import (
	"context"
	"crypto/x509"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/content/contenttest"
	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/edit"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"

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

	ref := contentports.Ref{Owner: "o", Repo: "n", Number: 0}

	payload := contentports.Payload{Title: "t", Body: "body", Ref: ref, Seen: [32]byte{}}

	got, err := srv.client.Write(t.Context(), payload)
	if err != nil {
		t.Fatal(err)
	}

	if sent := srv.sent["POST /repos/o/n/issues"]; got.Number != 7 || sent != "{\"title\":\"t\",\"body\":\"body\"}\n" {
		t.Fatalf("sent = %q, result = %+v", sent, got)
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

// fakeTransport is the hand-written double of contentports.Transport; only Write is stubbed.
type fakeTransport struct{ contentports.Transport }

func (fakeTransport) Write(context.Context, contentports.Payload) (contentports.Result, error) {
	return contentports.Result{}, context.Canceled
}

var _ contentports.Transport = fakeTransport{Transport: nil}

// sealTransport is the writer's transport for a sealed payload: it reads a fixed target and
// sends nothing, because the test sends the payload through the adapter.
type sealTransport struct{ target write.Target }

func (s sealTransport) Target(context.Context, ref.Ref) (write.Target, error) { return s.target, nil }

func (sealTransport) Write(context.Context, write.Sealed, write.ApplyOptions) error { return nil }

func issueRef(kind ref.KindName) ref.Ref {
	return ref.Ref{Kind: kind, Repo: ref.Repo{Owner: "o", Name: "n"}, ID: "", Commit: "", Path: "", Number: 7}
}

func TestSealedIssueGoesThroughTheAdapter(t *testing.T) {
	t.Parallel()

	srv := newRig(t, http.StatusOK, issue("old", "3"), issue("old", "3"))

	live, err := srv.client.Target(t.Context(), contentports.Ref{Owner: "o", Repo: "n", Number: 7})
	if err != nil {
		t.Fatal(err)
	}

	title, body := "new", "# new\n\nchanged\n"
	transport := sealTransport{target: write.Target{
		Current: doc.Parse([]byte("# old\n\nb\n"), doc.Markdown), Snapshot: live.Snapshot,
		Version: live.Version, Visibility: ref.Private, Exists: true,
	}}
	patch := edit.Patch{Title: &title, Body: &body, Record: nil, Meta: nil, Sections: nil}
	sealed := contenttest.SealPatch(t, transport, issueRef(ref.Issue), patch)

	payload, err := githubcontent.Payload(sealed)
	if err != nil {
		t.Fatal(err)
	}

	_, err = srv.client.Write(t.Context(), payload)
	if err != nil {
		t.Fatal(err)
	}

	want := "{\"title\":\"new\",\"body\":\"# new\\n\\nchanged\\n\"}\n"
	if got := srv.sent["PATCH "+issuePath]; got != want {
		t.Errorf("sent = %q, want %q", got, want)
	}
}

func TestPayloadRefusesWhatTheAdapterCannotSend(t *testing.T) {
	t.Parallel()

	title, body := "t", "# t\n"
	tests := []struct {
		title *string
		cause error
		kind  ref.KindName
	}{
		{&title, githubcontent.ErrNotIssue, ref.Pull},
		{nil, githubcontent.ErrNoTitle, ref.Issue},
	}

	missing := write.Target{Current: nil, Version: 0, Snapshot: [32]byte{}, Visibility: ref.Public, Exists: false}
	transport := sealTransport{target: missing}

	for _, test := range tests {
		t.Run(test.cause.Error(), func(t *testing.T) {
			t.Parallel()

			patch := edit.Patch{Title: test.title, Body: &body, Record: nil, Meta: nil, Sections: nil}
			sealed := contenttest.SealPatch(t, transport, issueRef(test.kind), patch)

			_, err := githubcontent.Payload(sealed)

			var failure *contentports.Error
			if !errors.As(err, &failure) || failure.Code != contentports.CodeInvalid || !errors.Is(err, test.cause) {
				t.Fatalf("Payload() error = %v, want content.invalid caused by %v", err, test.cause)
			}
		})
	}
}
