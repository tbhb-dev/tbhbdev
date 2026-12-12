// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package releasehttps_test runs the release command against a local HTTPS server through the
// GitHub adapter. It is its own component because only a composition may import both.
package releasehttps_test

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
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/githubcontent"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/cmd/release"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/contentports"
)

const (
	version     = "1.2.3"
	cmdDraft    = "draft"
	flagRepo    = "--repo"
	flagCommit  = "--commit"
	testCommit  = "abc123"
	testRepo    = "o/n"
	releasePath = "POST /repos/o/n/releases"
)

// github is a local HTTPS server that plays GitHub and records each write it receives.
type github struct {
	sent map[string]string
	mu   sync.Mutex
}

// live reads the writer's target from the local server.
type live struct{ client *githubcontent.Client }

func (l live) Target(ctx context.Context, reference ref.Ref) (write.Target, error) {
	found, err := l.client.Target(ctx, contentports.Ref{
		Owner: reference.Repo.Owner, Repo: reference.Repo.Name, Number: reference.Number,
	})
	if err != nil {
		return write.Target{}, fmt.Errorf("target: %w", err)
	}

	return write.Target{
		Current: doc.Parse([]byte{}, doc.Markdown), Version: found.Version, Snapshot: found.Snapshot,
		Visibility: ref.Public, Exists: found.Exists,
	}, nil
}

func newGitHub(t *testing.T) (*github, release.Deps, *bytes.Buffer) {
	t.Helper()

	srv := &github{sent: map[string]string{}, mu: sync.Mutex{}}
	server := httptest.NewTLSServer(http.HandlerFunc(func(out http.ResponseWriter, req *http.Request) {
		srv.mu.Lock()
		defer srv.mu.Unlock()

		if req.Method != http.MethodGet {
			raw, err := io.ReadAll(req.Body)
			if err != nil {
				panic(err)
			}

			srv.sent[req.Method+" "+req.URL.Path] = string(raw)
		}

		_, err := io.WriteString(out, `{"private":false}`)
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

	pass := contenttest.Pass{}

	var out bytes.Buffer

	deps := release.Deps{
		Writer: write.Writer{
			Kinds: nil, Transport: live{client: client}, Schema: pass, Linter: pass, Scanner: pass,
			Attribute: attribute.Ports{Identity: pass, Trailers: pass},
		},
		Courier: githubcontent.Courier{Client: client, Head: "", Base: ""},
		Now:     func() time.Time { return time.Date(2026, 12, 11, 0, 0, 0, 0, time.UTC) },
		Stdout:  &out,
	}

	return srv, deps, &out
}

func (g *github) sentTo(key string) (string, bool) {
	g.mu.Lock()
	defer g.mu.Unlock()

	body, ok := g.sent[key]

	return body, ok
}

// TestDraftCreatesTheRelease runs the command against a local HTTPS server and reads the draft
// release GitHub received and the audit line the command printed.
func TestDraftCreatesTheRelease(t *testing.T) {
	t.Parallel()

	srv, deps, out := newGitHub(t)

	err := release.Run(t.Context(), deps, []string{cmdDraft, version, flagRepo, testRepo, flagCommit, testCommit})
	if err != nil {
		t.Fatalf("Run() error = %v", err)
	}

	want := `{"tag_name":"v1.2.3","target_commitish":"` + testCommit +
		`","name":"v1.2.3","body":"Skeleton release 1.2.3.\n","draft":true}` + "\n"
	if sent, _ := srv.sentTo(releasePath); sent != want {
		t.Errorf("release sent = %q, want %q", sent, want)
	}

	var entry write.Entry

	err = json.Unmarshal(out.Bytes(), &entry)
	if err != nil || entry.Verb != "create" || entry.Repo != testRepo || entry.Kind != string(ref.Release) {
		t.Errorf("stdout = %q, %v, want one audit line for a release create in %s", out.String(), err, testRepo)
	}
}

// TestDraftRefusesBadInput checks that notes that omit the version and a malformed repository are
// refused, that a refusal carries the code the command line maps to an exit class, and that nothing is sent.
func TestDraftRefusesBadInput(t *testing.T) {
	t.Parallel()

	srv, deps, out := newGitHub(t)

	args := []string{cmdDraft, version, flagRepo, testRepo, flagCommit, testCommit, "--notes", "Nothing here."}
	err := release.Run(t.Context(), deps, args)

	failure, ok := errors.AsType[*contentports.Error](err)
	if _, sent := srv.sentTo(releasePath); !ok || failure.Code != contentports.CodeInvalid || sent {
		t.Errorf("Run() error = %v, sent %v, want code %s and nothing sent", err, sent, contentports.CodeInvalid)
	}

	err = release.Run(t.Context(), deps, []string{cmdDraft, version, flagRepo, "nope", flagCommit, testCommit})
	if !errors.Is(err, release.ErrRepo) || out.Len() != 0 {
		t.Errorf("Run() error = %v, want %v", err, release.ErrRepo)
	}
}
