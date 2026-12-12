// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package githubrepo_test

import (
	"context"
	"crypto/x509"
	"fmt"
	"io"
	"iter"
	"net/http"
	"net/http/httptest"
	"slices"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/pr"
)

type fakePullRequestReader struct {
	err  error
	list iter.Seq2[pr.Summary, error]
	view pr.View
}

var _ pr.Reader = (*fakePullRequestReader)(nil)

func (f *fakePullRequestReader) PullRequest(context.Context, string, string, int) (pr.View, error) {
	return f.view, f.err
}

func (f *fakePullRequestReader) ListPullRequests(
	context.Context, string, string, pr.ListFilter,
) iter.Seq2[pr.Summary, error] {
	return f.list
}

func newMuxRig(t *testing.T, handler http.HandlerFunc) *rig {
	t.Helper()

	srv := new(rig)
	srv.server = httptest.NewTLSServer(http.HandlerFunc(func(out http.ResponseWriter, req *http.Request) {
		srv.requests.Add(1)
		handler(out, req)
	}))
	t.Cleanup(srv.server.Close)

	pool := x509.NewCertPool()
	pool.AddCert(srv.server.Certificate())
	srv.client = srv.build(pool)

	return srv
}

func writeJSON(out http.ResponseWriter, body string) {
	out.Header().Set("Content-Type", "application/json")
	out.WriteHeader(http.StatusOK)

	_, err := io.WriteString(out, body)
	if err != nil {
		panic(err)
	}
}

func TestPullRequestProjectsViewAndPagesFiles(t *testing.T) {
	t.Parallel()

	var srv *rig

	srv = newMuxRig(t, func(out http.ResponseWriter, req *http.Request) {
		switch req.URL.Path {
		case "/repos/o/r/pulls/7":
			writeJSON(out, `{
				"number": 7,
				"state": "open",
				"draft": true,
				"mergeable_state": "clean",
				"head": {"ref": "topic"},
				"base": {"ref": "main"}
			}`)
		case "/repos/o/r/pulls/7/files":
			page := req.URL.Query().Get("page")
			if page == "" || page == "1" {
				out.Header().Set("Link", fmt.Sprintf(`<%s/repos/o/r/pulls/7/files?page=2>; rel="next"`, srv.server.URL))
				writeJSON(out, `[{"filename":"a.go"}]`)

				return
			}

			writeJSON(out, `[{"filename":"b.go"}]`)
		default:
			http.NotFound(out, req)
		}
	})

	view, err := srv.client.PullRequest(t.Context(), "o", "r", 7)
	if err != nil {
		t.Fatal(err)
	}

	assertView(t, view)

	if got := srv.requests.Load(); got != 3 || srv.reserved != 3 {
		t.Fatalf("requests = %d reserved = %d, want 3 and 3", got, srv.reserved)
	}
}

func assertView(t *testing.T, view pr.View) {
	t.Helper()

	if view.Number != 7 || view.State != "open" || !view.Draft || view.MergeState != "clean" ||
		view.Head != "topic" || view.Base != "main" || !slices.Equal(view.Files, []string{"a.go", "b.go"}) {
		t.Fatalf("view = %+v", view)
	}
}

func TestListPullRequestsFiltersAndPagesLazily(t *testing.T) {
	t.Parallel()

	var srv *rig

	srv = newMuxRig(t, func(out http.ResponseWriter, req *http.Request) {
		if req.URL.Path != "/repos/o/r/pulls" {
			http.NotFound(out, req)

			return
		}

		if req.URL.Query().Get("state") != "open" {
			t.Fatalf("state query = %q, want open", req.URL.Query().Get("state"))
		}

		page := req.URL.Query().Get("page")
		if page == "" || page == "1" {
			out.Header().Set("Link", fmt.Sprintf(`<%s/repos/o/r/pulls?page=2>; rel="next"`, srv.server.URL))
			writeJSON(out, `[`+
				`{"number":1,"title":"one","state":"open","draft":false,`+
				`"user":{"login":"alice"},"head":{"ref":"h1"},"base":{"ref":"main"},"labels":[{"name":"bug"}]},`+
				`{"number":2,"title":"two","state":"open","draft":true,`+
				`"user":{"login":"bob"},"head":{"ref":"h2"},"base":{"ref":"main"},"labels":[{"name":"feat"}]}`+
				`]`)

			return
		}

		writeJSON(out, `[`+
			`{"number":3,"title":"three","state":"open","draft":false,`+
			`"user":{"login":"alice"},"head":{"ref":"h3"},"base":{"ref":"main"},"labels":[{"name":"bug"}]}`+
			`]`)
	})

	early := collectPullNumbers(t, srv.client, 1)
	if !slices.Equal(early, []int{1}) {
		t.Fatalf("early = %v, want [1]", early)
	}

	if got := srv.requests.Load(); got != 1 {
		t.Fatalf("requests after early break = %d, want 1 (lazy paging)", got)
	}

	all := collectPullNumbers(t, srv.client, 0)
	if !slices.Equal(all, []int{1, 3}) {
		t.Fatalf("all = %v, want [1, 3]", all)
	}
}

func collectPullNumbers(t *testing.T, reader pr.Reader, limit int) []int {
	t.Helper()

	var numbers []int

	for item, err := range reader.ListPullRequests(t.Context(), "o", "r", pr.ListFilter{
		Author: "alice",
		Labels: []string{"bug"},
	}) {
		if err != nil {
			t.Fatal(err)
		}

		numbers = append(numbers, item.Number)

		if limit > 0 && len(numbers) >= limit {
			break
		}
	}

	return numbers
}
