// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package github_test

import (
	"fmt"
	"strings"
	"testing"

	"github.com/tbhb-dev/tbhbdev/factory/mcp/internal/github"
)

const (
	repo     = "tbhb-dev/tbhbdev"
	evPR     = "pull_request"
	evCheck  = "check_run"
	evWF     = "workflow_run"
	actOpen  = "opened"
	ciName   = "ci"
	maxStr   = 2048
	badInput = "{not json"
)

const octoLogin = `"login":"octo"`

func sub(event string) github.Subscription {
	return github.Subscription{
		Provider: github.ToolsetName, Event: event, Repository: repo,
		Name: "", WorkflowPath: "", Action: nil, Conclusion: nil,
	}
}

func TestConsumerNameAndValidation(t *testing.T) {
	t.Parallel()

	if github.StreamName != "EVENTS" || github.FilterSubject != "events.github.*" {
		t.Fatalf("unexpected constants: %s %s", github.StreamName, github.FilterSubject)
	}

	name1 := github.ConsumerName("sess-1")
	if name1 != github.ConsumerName("sess-1") || name1 == github.ConsumerName("sess-2") ||
		!strings.HasPrefix(name1, "mcp-github-") {
		t.Fatalf("unexpected consumer name %q", name1)
	}

	store := github.NewStore()

	for _, mutate := range []func(*github.Subscription){
		func(item *github.Subscription) { item.Provider = "gitlab" },
		func(item *github.Subscription) { item.Event = "bad.*" },
		func(item *github.Subscription) { item.Repository = "bad" },
		func(item *github.Subscription) { item.Action = []string{} },
		func(item *github.Subscription) { item.Conclusion = []string{"x"} },
		func(item *github.Subscription) { item.Name = ciName },
		func(item *github.Subscription) { item.Event, item.WorkflowPath = evCheck, "a.yml" },
	} {
		invalid := sub(evPR)
		mutate(&invalid)

		_, err := store.Subscribe(invalid)
		if err == nil {
			t.Fatalf("expected validation error for %+v", invalid)
		}

		if invalid.WorkflowPath != "" && !strings.Contains(err.Error(), "workflowPath") {
			t.Fatalf("expected workflowPath in error %q", err)
		}
	}

	bad := sub(evPR)
	bad.Provider = "gitlab"

	_, err := store.Unsubscribe(bad)
	if err == nil {
		t.Fatal("expected unsubscribe error for bad provider")
	}
}

func TestStoreSubscribeMatchAndUnsubscribe(t *testing.T) {
	t.Parallel()

	store := github.NewStore()
	prSub := sub(evPR)
	prSub.Action = []string{actOpen, actOpen}

	subs, err := store.Subscribe(prSub)
	if err != nil || len(subs) != 1 || len(subs[0].Action) != 1 {
		t.Fatalf("subscribe pr: %v %+v", err, subs)
	}

	subs, err = store.Subscribe(prSub)
	if err != nil || len(subs) != 1 {
		t.Fatalf("duplicate subscribe: %v %+v", err, subs)
	}

	checkSub := sub(evCheck)
	checkSub.Conclusion, checkSub.Name = []string{"failure"}, ciName

	wfSub := sub(evWF)
	wfSub.WorkflowPath = ".github/workflows/ci.yml"

	for _, extra := range []github.Subscription{checkSub, wfSub} {
		_, err = store.Subscribe(extra)
		if err != nil {
			t.Fatal(err)
		}
	}

	repoField := `"repository":{"full_name":"tbhb-dev/tbhbdev"}`
	cases := []struct {
		event string
		body  string
		want  bool
	}{
		{evPR, `{"action":"opened","repository":{"full_name":"TBHB-DEV/tbhbdev"}}`, true},
		{evPR, `{` + repoField + `,"action":"closed"}`, false},
		{evCheck, `{` + repoField + `,"check_run":{"name":"ci","conclusion":"failure"}}`, true},
		{evCheck, `{` + repoField + `,"check_run":{"name":"ci","conclusion":"success"}}`, false},
		{evWF, `{` + repoField + `,"workflow_run":{"path":".github/workflows/ci.yml"}}`, true},
	}

	for _, testCase := range cases {
		if got := store.Matches(testCase.event, []byte(testCase.body)); got != testCase.want {
			t.Fatalf("match %s %s = %v, want %v", testCase.event, testCase.body, got, testCase.want)
		}
	}

	subs, err = store.Unsubscribe(prSub)
	if err != nil || len(subs) != 2 {
		t.Fatalf("unsubscribe: %v %+v", err, subs)
	}

	if store.Matches(evPR, []byte(`{"action":"opened","repository":{"full_name":"tbhb-dev/tbhbdev"}}`)) {
		t.Fatal("matched after unsubscribe")
	}
}

func TestCompact(t *testing.T) {
	t.Parallel()

	_, err := github.Compact(evPR, []byte(badInput))
	if err == nil {
		t.Fatal("expected error for invalid JSON")
	}

	_, err = github.Compact(evPR, []byte(`{}{}`))
	if err == nil {
		t.Fatal("expected error for trailing JSON")
	}

	// Multibyte rune straddles the 2048-byte cut and must not be split.
	longBody := strings.Repeat("a", maxStr-1) + "é<>&"
	raw := fmt.Sprintf(
		`{"node_id":"N1","url":"https://api","commits_url":"https://c","html_url":"https://h",`+
			`"_links":{},"reactions":{},"sender":{"login":"octo","type":"User","avatar_url":"https://a"},`+
			`"repository":{"full_name":"tbhb-dev/tbhbdev","default_branch":"main","private":false,"id":1},`+
			`"organization":{"id":9,"login":"tbhb-dev"},"body":%q}`,
		longBody,
	)

	gotBytes, err := github.Compact("deployment", []byte(raw))
	if err != nil {
		t.Fatal(err)
	}

	got := string(gotBytes)
	for _, banned := range []string{"node_id", "commits_url", "avatar_url", "_links", "reactions", `"url"`} {
		if strings.Contains(got, banned) {
			t.Fatalf("compacted payload kept %s: %s", banned, got)
		}
	}

	for _, want := range []string{`"html_url":"https://h"`, octoLogin, `"id":9`, `bytes cut]`} {
		if !strings.Contains(got, want) {
			t.Fatalf("compacted payload missing %s: %s", want, got)
		}
	}

	if strings.Contains(got, "\uFFFD") {
		t.Fatalf("compacted payload split UTF-8 rune: %s", got)
	}
}

func TestCompactPerEventKeepLists(t *testing.T) {
	t.Parallel()

	for _, testCase := range []struct {
		event, raw string
		keep, drop []string
	}{
		{
			evPR,
			`{"action":"opened","number":7,"installation":{"id":1},"organization":{"id":2},` +
				`"pull_request":{"number":7,"title":"fix","state":"open","draft":false,"merged":false,` +
				`"locked":true,"milestone":{"title":"m1"},"author_association":"OWNER",` +
				`"html_url":"https://h","head":{"ref":"feat","sha":"abc","repo":{"name":"tbhbdev"}}},` +
				`"repository":{"full_name":"tbhb-dev/tbhbdev","private":false},"sender":{"login":"octo","id":42}}`,
			[]string{`"action":"opened"`, `"title":"fix"`, `"ref":"feat"`, `"name":"tbhbdev"`, octoLogin},
			[]string{`"locked"`, `"milestone"`, `"installation"`, `"organization"`, `"author_association"`},
		},
		{
			evCheck,
			`{"action":"completed","installation":{"id":1},"check_run":{"id":9,"name":"ci",` +
				`"status":"completed","conclusion":"failure","external_id":"ext",` +
				`"check_suite":{"id":5,"head_branch":"main","app":{"slug":"github-actions"}},` +
				`"pull_requests":[{"number":7,"head":{"ref":"feat","repo":{"name":"tbhbdev"}}}]}}`,
			[]string{`"name":"ci"`, `"conclusion":"failure"`, `"head_branch":"main"`, `"name":"tbhbdev"`},
			[]string{`"external_id"`, `"github-actions"`, `"installation"`},
		},
		{
			evWF,
			`{"action":"completed","workflow":{"id":1},"workflow_run":{"id":8,"name":"ci",` +
				`"path":".github/workflows/ci.yml","conclusion":"failure","run_number":3,` +
				`"actor":{"login":"octo","type":"User","site_admin":true},"referenced_workflows":[{"path":"x"}]}}`,
			[]string{`"path":".github/workflows/ci.yml"`, `"conclusion":"failure"`, octoLogin},
			[]string{`"site_admin"`, `"referenced_workflows"`, `"workflow":`},
		},
		{
			"push",
			`{"ref":"refs/heads/main","before":"000","after":"111","forced":false,` +
				`"pusher":{"name":"push-user","email":"push@example.invalid"},` +
				`"head_commit":{"id":"111","message":"msg","author":{"name":"auth-user"}},` +
				`"commits":[{"id":"111","message":"msg",` +
				`"committer":{"name":"comm-user","email":"comm@example.invalid"}}],` +
				`"repository":{"full_name":"tbhb-dev/tbhbdev","id":99}}`,
			[]string{`"ref":"refs/heads/main"`, `"name":"push-user"`, `"name":"auth-user"`, `"name":"comm-user"`},
			[]string{`"id":99`},
		},
	} {
		t.Run(testCase.event, func(t *testing.T) {
			t.Parallel()
			assertCompacted(t, testCase.event, testCase.raw, testCase.keep, testCase.drop)
		})
	}
}

func assertCompacted(t *testing.T, event, raw string, keep, drop []string) {
	t.Helper()

	gotBytes, err := github.Compact(event, []byte(raw))
	if err != nil {
		t.Fatal(err)
	}

	got := string(gotBytes)
	for _, want := range keep {
		if !strings.Contains(got, want) {
			t.Fatalf("missing %s in %s", want, got)
		}
	}

	for _, banned := range drop {
		if strings.Contains(got, banned) {
			t.Fatalf("unexpected %s in %s", banned, got)
		}
	}
}
