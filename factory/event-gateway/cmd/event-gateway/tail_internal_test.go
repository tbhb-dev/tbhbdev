// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"context"
	"fmt"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func TestEventsTail(t *testing.T) {
	const (
		token = "test-tail-token"
		query = "private=tail-query"
		old   = `{"events":[{"seq":4}],"last_seq":4}`
		newer = `{"events":[{"seq":5,
"event":"push"}],"last_seq":5}`
		line  = "{\"seq\":5,\"event\":\"push\"}\n"
		match = "&event=pull_request.opened&provider=github"
	)

	type poll struct {
		after  string
		body   string
		status int
	}

	for _, test := range []struct {
		name, stdout, warning, failure string
		args                           []string
		polls                          []poll
	}{
		{
			name: "start at end", stdout: line,
			polls: []poll{{"0", old, http.StatusOK}, {"4", newer, http.StatusOK}, {"5", "", 0}},
		},
		{
			name: "resume with filters", stdout: line,
			args:  []string{"-from", "4", "-provider", "github", "-event", "pull_request.opened"},
			polls: []poll{{"4" + match, newer, http.StatusOK}, {"5" + match, "", 0}},
		},
		{
			name: "gap", stdout: line, warning: "2 to 4",
			args: []string{"-from", "1"},
			polls: []poll{
				{"1", `{"events":[],"last_seq":4,"gap":{"from":2,"to":4}}`, http.StatusOK},
				{"4", newer, http.StatusOK},
				{"5", "", 0},
			},
		},
		{
			name: "unauthorized", failure: "token rejected",
			polls: []poll{{"0", token, http.StatusUnauthorized}},
		},
		{
			name: "forbidden", failure: "token rejected",
			polls: []poll{{"0", token, http.StatusForbidden}},
		},
		{
			name: "retry outage", stdout: line, warning: "HTTP 503", args: []string{"-from", "4"},
			polls: []poll{
				{"4", token, http.StatusServiceUnavailable},
				{"4", token, http.StatusServiceUnavailable},
				{"4", newer, http.StatusOK},
				{"5", "", 0},
			},
		},
		{
			name: "cancel request", polls: []poll{{"0", "", 0}},
		},
	} {
		t.Run(test.name, func(t *testing.T) {
			ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
			defer cancel()

			var count atomic.Int32

			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				index := int(count.Add(1)) - 1
				if index >= len(test.polls) {
					t.Error("unexpected request")
					cancel()

					return
				}

				step := test.polls[index]
				if r.Method != http.MethodGet || r.URL.Path != "/v1/events" {
					t.Errorf("got %s %s, want GET /v1/events", r.Method, r.URL.Path)
				}
				if r.Header.Get("Authorization") != "Bearer "+token {
					t.Error("missing bearer token")
				}

				values := r.URL.Query()
				values.Del("private")
				if got, want := values.Encode(), "after="+step.after; got != want {
					t.Errorf("got query %q, want %q", got, want)
				}

				if step.status == 0 {
					cancel()
					<-r.Context().Done()

					return
				}

				w.WriteHeader(step.status)

				if _, err := fmt.Fprint(w, step.body); err != nil {
					t.Error(err)
				}
			}))
			defer server.Close()

			t.Setenv("EVENT_GATEWAY_URL", server.URL+"?"+query)
			t.Setenv("EVENT_GATEWAY_TOKEN", token)

			var stdout, stderr strings.Builder

			args := append([]string{"events", "tail", "-interval", "1ms"}, test.args...)
			err := run(ctx, &stdout, slog.NewTextHandler(&stderr, nil), args)
			if test.failure == "" {
				checkEqual(t, err, nil)
			} else if err == nil || !strings.Contains(err.Error(), test.failure) {
				t.Errorf("run error = %v, want %q", err, test.failure)
			}

			checkEqual(t, int(count.Load()), len(test.polls))
			checkEqual(t, stdout.String(), test.stdout)
			if test.warning == "" {
				checkEqual(t, stderr.String(), "")
			} else {
				checkEqual(t, strings.Count(stderr.String(), "\n"), 1)
				checkEqual(t, strings.Contains(stderr.String(), test.warning), true)
			}

			diagnostics := fmt.Sprint(err, stderr.String())
			checkEqual(t, strings.Contains(diagnostics, token), false)
			checkEqual(t, strings.Contains(diagnostics, query), false)
		})
	}
}
