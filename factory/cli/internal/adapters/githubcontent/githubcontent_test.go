// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package githubcontent_test

import (
	"bytes"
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
	"time"

	"go.tbhb.dev/tbhbdev/factory/content/attribute"
	"go.tbhb.dev/tbhbdev/factory/content/contenttest"
	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/edit"
	"go.tbhb.dev/tbhbdev/factory/content/kind"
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

// live reads the writer's target from the same local server the issue is sent to.
type live struct{ client *githubcontent.Client }

func (l live) Target(ctx context.Context, reference ref.Ref) (write.Target, error) {
	found, err := l.client.Target(ctx, contentports.Ref{
		Owner: reference.Repo.Owner, Repo: reference.Repo.Name, Number: reference.Number,
	})
	if err != nil {
		return write.Target{}, fmt.Errorf("target: %w", err)
	}

	return write.Target{
		Current: doc.Parse([]byte("# old\n\nb\n"), doc.Markdown), Version: found.Version, Snapshot: found.Snapshot,
		Visibility: ref.Public, Exists: found.Exists,
	}, nil
}

func TestSendSealedIssueThroughTheAdapter(t *testing.T) {
	t.Parallel()

	srv := newRig(t, http.StatusOK, issue("old", "3"), issue("old", "3"), issue("old", "3"))

	var registry kind.Registry

	err := registry.Register(kind.Kind{
		Name: string(ref.Issue), Schema: nil, Validate: func(kind.Subject) []kind.Finding { return nil },
		Lint: kind.LintProfile{ValePath: "", ValeSection: "", CSpell: false, Rumdl: false},
	})
	if err != nil {
		t.Fatal(err)
	}

	pass := contenttest.Pass{}
	sender := write.Sender{
		Writer: write.Writer{
			Kinds: &registry, Transport: live{client: srv.client}, Schema: pass, Linter: pass, Scanner: pass,
			Attribute: attribute.Ports{Identity: pass, Trailers: pass},
		},
		Transport: githubcontent.Courier{Client: srv.client},
		Audit:     write.LineSink{Out: io.Discard, Now: time.Now},
		DryRun:    false,
	}
	reference := ref.Ref{
		Kind: ref.Issue, Repo: ref.Repo{Owner: "o", Name: "n"}, ID: "", Commit: "", Path: "", Number: 7,
	}
	body := "# New title\n\nnew text\n"
	patch := edit.Patch{Title: nil, Body: &body, Record: nil, Meta: nil, Sections: nil}

	_, err = sender.Send(t.Context(), reference, patch, write.ApplyOptions{
		Expect: write.Expect{Version: nil, Digest: [32]byte{}}, LockHeld: false,
	})
	if err != nil {
		t.Fatal(err)
	}

	if sent := srv.sent["PATCH "+issuePath]; sent != "{\"title\":\"New title\",\"body\":\"new text\\n\"}\n" {
		t.Fatalf("sent = %q", sent)
	}
}

func TestSendAuditsTheNumberGitHubAssigned(t *testing.T) {
	t.Parallel()

	srv := newRig(t, http.StatusOK)

	var registry kind.Registry

	err := registry.Register(kind.Kind{
		Name: string(ref.Issue), Schema: nil, Validate: func(kind.Subject) []kind.Finding { return nil },
		Lint: kind.LintProfile{ValePath: "", ValeSection: "", CSpell: false, Rumdl: false},
	})
	if err != nil {
		t.Fatal(err)
	}

	var audit bytes.Buffer

	pass := contenttest.Pass{}
	sender := write.Sender{
		Writer: write.Writer{
			Kinds: &registry, Transport: live{client: srv.client}, Schema: pass, Linter: pass, Scanner: pass,
			Attribute: attribute.Ports{Identity: pass, Trailers: pass},
		},
		Transport: githubcontent.Courier{Client: srv.client},
		Audit:     write.LineSink{Out: &audit, Now: time.Now},
		DryRun:    false,
	}
	reference := ref.Ref{
		Kind: ref.Issue, Repo: ref.Repo{Owner: "o", Name: "n"}, ID: "", Commit: "", Path: "", Number: 0,
	}
	body := "# New title\n\nnew text\n"
	patch := edit.Patch{Title: nil, Body: &body, Record: nil, Meta: nil, Sections: nil}

	_, err = sender.Send(t.Context(), reference, patch, write.ApplyOptions{
		Expect: write.Expect{Version: nil, Digest: [32]byte{}}, LockHeld: false,
	})
	if err != nil {
		t.Fatal(err)
	}

	var entry write.Entry

	err = json.Unmarshal(audit.Bytes(), &entry)
	if err != nil {
		t.Fatal(err)
	}

	if entry.Verb != "create" || entry.Number != 7 {
		t.Fatalf("audit entry = %+v, want a create of issue 7", entry)
	}
}
