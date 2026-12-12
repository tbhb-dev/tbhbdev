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
	"maps"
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

const (
	issuePath   = "/repos/o/n/issues/7"
	commentKind = "issue-comment"
)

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

// sentSnapshot copies the recorded writes under the handler's lock.
func (srv *rig) sentSnapshot() map[string]string {
	srv.mu.Lock()
	defer srv.mu.Unlock()

	return maps.Clone(srv.sent)
}

const pullKey = "PATCH /repos/o/n/pulls/7"

func issue(title, version string) string {
	return `{"title":"` + title + `","body":"b","state":"open","labels":[{"name":"x"}],"version":` + version + `}`
}

func TestCreateSendsTheIssue(t *testing.T) {
	t.Parallel()

	for _, row := range []struct {
		name, issueType, want string
	}{
		{"untyped", "", "{\"title\":\"t\",\"body\":\"body\"}\n"},
		{"typed", "Decision", "{\"title\":\"t\",\"body\":\"body\",\"type\":\"Decision\"}\n"},
	} {
		t.Run(row.name, func(t *testing.T) {
			t.Parallel()

			srv := newRig(t, http.StatusOK)

			payload := contentports.Payload{
				Title:     "t",
				Body:      "body",
				Head:      "",
				Base:      "",
				Tag:       "",
				Commit:    "",
				IssueType: row.issueType,
				Op:        contentports.OpIssue,
				Ref:       contentports.Ref{Owner: "o", Repo: "n", Number: 0},
				Seen:      [32]byte{},
			}

			got, err := srv.client.Write(t.Context(), payload)
			if err != nil {
				t.Fatal(err)
			}

			sent := srv.sentSnapshot()["POST /repos/o/n/issues"]
			if got.Number != 7 || sent != row.want {
				t.Fatalf("sent = %q, result = %+v, want %q", sent, got, row.want)
			}
		})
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

	var payload contentports.Payload

	payload.Title, payload.Body, payload.Ref, payload.Seen = "new", "b", ref, target.Snapshot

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

	if sent := srv.sentSnapshot(); sent["PATCH "+issuePath] == "" {
		t.Fatalf("sent = %v, want a PATCH", sent)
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

	if sent := srv.sentSnapshot(); len(sent) != 0 {
		t.Fatalf("a stale write sent %v", sent)
	}
}

func TestCreatePullRequestSendsTheBranches(t *testing.T) {
	t.Parallel()

	srv := newRig(t, http.StatusOK)

	payload := contentports.Payload{
		Title:     "t",
		Body:      "body",
		Head:      "topic",
		Base:      "main",
		Tag:       "",
		Commit:    "",
		IssueType: "",
		Op:        contentports.OpPRCreate,
		Ref:       contentports.Ref{Owner: "o", Repo: "n", Number: 0},
		Seen:      [32]byte{},
	}

	got, err := srv.client.Write(t.Context(), payload)
	if err != nil {
		t.Fatal(err)
	}

	want := "{\"title\":\"t\",\"head\":\"topic\",\"base\":\"main\",\"body\":\"body\"}\n"
	if sent := srv.sentSnapshot()["POST /repos/o/n/pulls"]; got.Number != 7 || sent != want {
		t.Fatalf("sent = %q, result = %+v", sent, got)
	}
}

func TestNumberedWritesSendWhenTheTargetIsUnchanged(t *testing.T) {
	t.Parallel()

	cases := []struct {
		name string
		key  string
		want string
		op   contentports.Op
	}{
		{"comment", "POST /repos/o/n/issues/7/comments", "{\"body\":\"b2\"}\n", contentports.OpComment},
		{"edit", pullKey, "{\"title\":\"t2\",\"body\":\"b2\"}\n", contentports.OpPREdit},
		{"title", pullKey, "{\"title\":\"t2\"}\n", contentports.OpPRTitle},
		{"close", pullKey, "{\"state\":\"closed\"}\n", contentports.OpPRClose},
	}

	for _, scenario := range cases {
		t.Run(scenario.name, func(t *testing.T) {
			t.Parallel()

			srv := newRig(t, http.StatusOK, issue("old", "3"), issue("old", "3"))
			ref := contentports.Ref{Owner: "o", Repo: "n", Number: 7}

			target, err := srv.client.Target(t.Context(), ref)
			if err != nil {
				t.Fatal(err)
			}

			payload := contentports.Payload{
				Title:     "t2",
				Body:      "b2",
				Head:      "",
				Base:      "",
				Tag:       "",
				Commit:    "",
				IssueType: "",
				Op:        scenario.op,
				Ref:       ref,
				Seen:      target.Snapshot,
			}

			got, err := srv.client.Write(t.Context(), payload)
			if err != nil {
				t.Fatal(err)
			}

			all := srv.sentSnapshot()
			if sent := all[scenario.key]; got.Number != 7 || sent != scenario.want {
				t.Fatalf("sent = %v, result = %+v, want %q at %s", all, got, scenario.want, scenario.key)
			}
		})
	}
}

func TestNumberedWritesRefuseAMovedTarget(t *testing.T) {
	t.Parallel()

	for _, kind := range []contentports.Op{
		contentports.OpComment, contentports.OpPREdit, contentports.OpPRTitle, contentports.OpPRClose,
	} {
		srv := newRig(t, http.StatusOK, issue("moved", "4"))

		var payload contentports.Payload

		payload.Op, payload.Ref = kind, contentports.Ref{Owner: "o", Repo: "n", Number: 7}

		_, err := srv.client.Write(t.Context(), payload)

		sent := srv.sentSnapshot()

		var failure *contentports.Error

		if !errors.As(err, &failure) || failure.Code != contentports.CodeStale || len(sent) != 0 {
			t.Fatalf("op %d: err = %v, sent = %v, want a content.stale refusal and no write", kind, err, sent)
		}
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

func newSender(t *testing.T, srv *rig, audit io.Writer) write.Sender {
	t.Helper()

	return newKindSender(t, srv, audit, ref.Issue)
}

func newKindSender(t *testing.T, srv *rig, audit io.Writer, name ref.KindName) write.Sender {
	t.Helper()

	var registry kind.Registry

	err := registry.Register(kind.Kind{
		Name: string(name), Schema: nil, Validate: func(kind.Subject) []kind.Finding { return nil },
		Lint: kind.LintProfile{ValePath: "", ValeSection: "", CSpell: false, Rumdl: false},
	})
	if err != nil {
		t.Fatal(err)
	}

	pass := contenttest.Pass{}

	return write.Sender{
		Writer: write.Writer{
			Kinds: &registry, Transport: live{client: srv.client}, Schema: pass, Linter: pass, Scanner: pass,
			Attribute: attribute.Ports{Identity: pass, Trailers: pass},
		},
		Transport: githubcontent.Courier{Client: srv.client, Head: "", Base: ""},
		Audit:     write.LineSink{Out: audit, Now: time.Now},
		DryRun:    false,
	}
}

func sendIssue(t *testing.T, sender write.Sender, number int) {
	t.Helper()

	sendBody(t, sender, number, "# New title\n\nnew text\n")
}

func sendBody(t *testing.T, sender write.Sender, number int, body string) {
	t.Helper()

	sendRef(t, sender, ref.Ref{
		Kind: ref.Issue, Repo: ref.Repo{Owner: "o", Name: "n"}, ID: "", Commit: "", Path: "", Number: number,
	}, body)
}

// targetRef is a reference to a target of the given kind in the repository o/n.
func targetRef(kind ref.KindName, id string, number int) ref.Ref {
	return ref.Ref{Kind: kind, Repo: ref.Repo{Owner: "o", Name: "n"}, ID: id, Commit: "", Path: "", Number: number}
}

func sendRef(t *testing.T, sender write.Sender, reference ref.Ref, body string) {
	t.Helper()

	patch := edit.Patch{Title: nil, Body: &body, Record: nil, Meta: nil, Sections: nil}

	_, err := sender.Send(t.Context(), reference, patch, write.ApplyOptions{
		Expect: write.Expect{Version: nil, Digest: [32]byte{}}, LockHeld: false, IssueType: "",
	})
	if err != nil {
		t.Fatal(err)
	}
}

func TestSendSealedIssueThroughTheAdapter(t *testing.T) {
	t.Parallel()

	srv := newRig(t, http.StatusOK, issue("old", "3"), issue("old", "3"), issue("old", "3"))

	sendIssue(t, newSender(t, srv, io.Discard), 7)

	if sent := srv.sentSnapshot()["PATCH "+issuePath]; sent != "{\"title\":\"New title\",\"body\":\"new text\\n\"}\n" {
		t.Fatalf("sent = %q", sent)
	}
}

func TestSendAuditsTheNumberGitHubAssigned(t *testing.T) {
	t.Parallel()

	srv := newRig(t, http.StatusOK)

	var audit bytes.Buffer

	sendIssue(t, newSender(t, srv, &audit), 0)

	var entry write.Entry

	err := json.Unmarshal(audit.Bytes(), &entry)
	if err != nil {
		t.Fatal(err)
	}

	if entry.Verb != "create" || entry.Number != 7 {
		t.Fatalf("audit entry = %+v, want a create of issue 7", entry)
	}
}

func TestSendIssueKeepsFrontMatterAndDropsOnlyTheTitle(t *testing.T) {
	t.Parallel()

	srv := newRig(t, http.StatusOK, issue("old", "3"), issue("old", "3"), issue("old", "3"))

	sendBody(t, newSender(t, srv, io.Discard), 7, "---\nrelates_to:\n  - o/n#1\n---\n# New title\n\nnew text\n")

	want := "{\"title\":\"New title\",\"body\":\"---\\nrelates_to:\\n  - o/n#1\\n---\\nnew text\\n\"}\n"
	if sent := srv.sentSnapshot()["PATCH "+issuePath]; sent != want {
		t.Fatalf("sent = %q, want %q", sent, want)
	}
}

func TestSendCreatesADraftRelease(t *testing.T) {
	t.Parallel()

	srv := newRig(t, http.StatusOK)

	sender := newKindSender(t, srv, io.Discard, ref.Release)

	reference := targetRef(ref.Release, "v1.2.3", 0)
	reference.Commit = "abc123"

	sendRef(t, sender, reference, "# v1.2.3\n\nSkeleton release 1.2.3.\n")

	want := "{\"tag_name\":\"v1.2.3\",\"target_commitish\":\"abc123\",\"name\":\"v1.2.3\"," +
		"\"body\":\"Skeleton release 1.2.3.\\n\",\"draft\":true}\n"
	if sent := srv.sentSnapshot()["POST /repos/o/n/releases"]; sent != want {
		t.Fatalf("sent = %q, want %q", sent, want)
	}
}

func TestSendPullRequestWritesChooseTheirOperation(t *testing.T) {
	t.Parallel()

	for _, row := range []struct {
		kind ref.KindName
		want string
	}{
		{ref.PullTitle, "{\"title\":\"New title\"}\n"},
		{ref.Pull, "{\"title\":\"New title\",\"body\":\"new text\\n\"}\n"},
	} {
		srv := newRig(t, http.StatusOK, issue("old", "3"), issue("old", "3"), issue("old", "3"))
		sender := newKindSender(t, srv, io.Discard, row.kind)

		sendRefBody(t, sender, row.kind, 7)

		if sent := srv.sentSnapshot()[pullKey]; sent != row.want {
			t.Errorf("%s sent %q, want %q", row.kind, sent, row.want)
		}
	}
}

func sendRefBody(t *testing.T, sender write.Sender, kind ref.KindName, number int) {
	t.Helper()

	body := "# New title\n\nnew text\n"
	reference := ref.Ref{
		Kind: kind, Repo: ref.Repo{Owner: "o", Name: "n"}, ID: "", Commit: "", Path: "", Number: number,
	}

	_, err := sender.Send(
		t.Context(),
		reference,
		edit.Patch{Title: nil, Body: &body, Record: nil, Meta: nil, Sections: nil},
		write.ApplyOptions{Expect: write.Expect{Version: nil, Digest: [32]byte{}}, LockHeld: false, IssueType: ""},
	)
	if err != nil {
		t.Fatal(err)
	}
}

func TestSendNewPullRequestOpensItFromTheCourierBranches(t *testing.T) {
	t.Parallel()

	srv := newRig(t, http.StatusOK)
	sender := newKindSender(t, srv, io.Discard, ref.Pull)
	sender.Transport = githubcontent.Courier{Client: srv.client, Head: "topic", Base: "main"}

	sendRefBody(t, sender, ref.Pull, 0)

	want := "{\"title\":\"New title\",\"head\":\"topic\",\"base\":\"main\",\"body\":\"new text\\n\"}\n"
	if sent := srv.sentSnapshot()["POST /repos/o/n/pulls"]; sent != want {
		t.Errorf("sent %q, want %q", sent, want)
	}
}

func TestSendCommentPostsTheWholeBodyAsAComment(t *testing.T) {
	t.Parallel()

	srv := newRig(t, http.StatusOK, issue("old", "3"), issue("old", "3"), issue("old", "3"))
	sendRef(t, newKindSender(t, srv, io.Discard, commentKind), targetRef(commentKind, "", 7), "# Heading\n\ntext\n")

	sent := srv.sentSnapshot()
	if got := sent["POST "+issuePath+"/comments"]; got != "{\"body\":\"# Heading\\n\\ntext\\n\"}\n" ||
		sent["PATCH "+issuePath] != "" {
		t.Fatalf("sent = %v, want one comment with the whole body", sent)
	}
}
