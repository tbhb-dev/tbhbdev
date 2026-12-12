// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package e2e_test

import (
	"bytes"
	"context"
	"crypto/x509"
	"io"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/support/testkit"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/githubcontent"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/cmd/pr"
)

const (
	pulls  = "/repos/example/project/pulls"
	detail = pulls + "/7"
	files  = detail + "/files"
	row    = `"number":7,"title":"Change","state":"open","draft":true,"user":{"login":"octocat"},` +
		`"labels":[{"name":"needs review"}],"head":{"ref":"topic","sha":"abc"},` +
		`"base":{"ref":"main","sha":"def"}`
	summary = `"head":{"ref":"topic","sha":"abc"},"base":{"ref":"main","sha":"def"},` +
		`"title":"Change","state":"open","author":"octocat","labels":["needs review"],"number":7,"draft":true`
)

func TestPullRequestTree(t *testing.T) {
	t.Parallel()

	var deps pr.Deps

	group := pr.Command(t.Context(), deps)

	err := testkit.CheckTree(group)
	if err != nil {
		t.Fatal(err)
	}

	for _, name := range []string{"view", "list"} {
		leaf, _, findErr := group.Find([]string{name})
		if findErr != nil || leaf.Name() != name || !leaf.Runnable() {
			t.Errorf("pr %s is missing or not runnable: %v", name, findErr)
		}
	}
}

func TestPullRequestReads(t *testing.T) {
	t.Parallel()

	server := httptest.NewTLSServer(http.HandlerFunc(servePulls))
	t.Cleanup(server.Close)

	pool := x509.NewCertPool()
	pool.AddCert(server.Certificate())

	reserved := 0

	client, err := githubcontent.New(server.URL, pool, func(context.Context) error {
		reserved++

		return nil
	}, func(context.Context) (string, error) { return "test-token", nil })
	if err != nil || client == nil {
		t.Fatalf("build GitHub client: %v", err)

		return
	}

	var out bytes.Buffer

	var deps pr.Deps

	deps.PullRequest, deps.OpenPullRequests, deps.Stdout = client.PullRequest, client.OpenPullRequests, &out

	for _, testCase := range []struct {
		want string
		args []string
	}{
		{"{" + summary + `,"mergeState":"blocked","files":["a.txt","b.txt"]}`, []string{"view", "--number", "7"}},
		{"[{" + summary + "}]", []string{"list", "--author", "Octocat", "--label", "Needs review"}},
	} {
		out.Reset()

		args := slices.Concat(testCase.args, []string{"--repo", "example/project", "--json"})
		err = pr.Run(t.Context(), deps, args)

		if err != nil || out.String() != testCase.want+"\n" {
			t.Errorf("%v returned %q, %v; want %s", args, out.String(), err, testCase.want)
		}
	}

	if reserved != 5 {
		t.Fatalf("reserved %d requests, want 5", reserved)
	}

	for _, readErr := range client.OpenPullRequests(t.Context(), "example", "project", "", "") {
		if readErr != nil {
			t.Fatal(readErr)
		}

		break
	}

	if reserved != 6 {
		t.Errorf("reserved %d requests after stopping on the first page, want 6", reserved)
	}
}

func servePulls(writer http.ResponseWriter, request *http.Request) {
	if request.Method != http.MethodGet || request.Header.Get("Authorization") != "Bearer test-token" {
		http.Error(writer, "unexpected request", http.StatusBadRequest)

		return
	}

	page := request.URL.Query().Get("page")

	body := map[string]string{
		detail: "{" + row + `,"mergeable_state":"blocked","changed_files":2}`,
		files:  `[{"filename":"a.txt"}]`,
		pulls: "[{" + strings.Replace(row, "octocat", "other", 1) + "},{" +
			strings.Replace(row, "needs review", "bug", 1) + "}]",
	}[request.URL.Path]
	if page == "2" {
		body = map[string]string{files: `[{"filename":"b.txt"}]`, pulls: "[{" + row + "}]"}[request.URL.Path]
	} else if request.URL.Path != detail {
		writer.Header().Set("Link", "<https://"+request.Host+request.URL.Path+`?page=2>; rel="next"`)
	}

	if body == "" || (request.URL.Path == pulls && request.URL.Query().Get("state") != "open") {
		http.NotFound(writer, request)

		return
	}

	_, err := io.WriteString(writer, body)
	if err != nil {
		panic(err)
	}
}
