// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

const (
	tailTestCommand = "tail"
	tailTestToken   = "test-tail-token"
	tailTestQuery   = "private=tail-query"
	tailTestEvent   = `{"events":[{"seq":15,
"event":"push"}],"last_seq":15}`
	tailTestLine = "{\"seq\":15,\"event\":\"push\"}\n"
	tailTestFrom = "-from"
	tailTestURL  = "-url"
)

type tailTestPoll struct {
	after  string
	body   string
	status int
}

type tailTest struct {
	stdout, warning string
	failure         error
	args            []string
	polls           []tailTestPoll
}

func TestEventsTail(t *testing.T) {
	const (
		full = `{"events":[{"seq":1},{"seq":2},{"seq":3},{"seq":4},{"seq":5},
{"seq":6},{"seq":7},{"seq":8},{"seq":9},{"seq":10}],"last_seq":10}`
		old   = `{"events":[{"seq":14}],"last_seq":14}`
		match = "&event=pull_request.opened&provider=github"
	)

	t.Setenv(gatewayTokenEnv, tailTestToken)

	for name, test := range map[string]tailTest{
		"start at end": {
			tailTestLine, "", nil,
			[]string{"-provider", parkedFixtureProvider, "-event", "pull_request.opened"},
			[]tailTestPoll{
				{"0", full, http.StatusOK},
				{"10", old, http.StatusOK},
				{"14" + match, tailTestEvent, http.StatusOK},
				{"15" + match, "", 0},
			},
		},
		"resume with filters": {
			tailTestLine, "", nil,
			[]string{tailTestFrom, "14", "-provider", parkedFixtureProvider, "-event", "pull_request.opened"},
			[]tailTestPoll{{"14" + match, tailTestEvent, http.StatusOK}, {"15" + match, "", 0}},
		},
		"gap": {
			tailTestLine, "2 to 14", nil,
			[]string{tailTestFrom, "1"},
			[]tailTestPoll{
				{"1", `{"events":[],"last_seq":14,"gap":{"from":2,"to":14}}`, http.StatusOK},
				{"14", tailTestEvent, http.StatusOK},
				{"15", "", 0},
			},
		},
		"unauthorized": {
			"", "", errGatewayToken, nil, []tailTestPoll{{"0", tailTestToken, http.StatusUnauthorized}},
		},
		"forbidden": {
			"", "", errGatewayToken, nil, []tailTestPoll{{"0", tailTestToken, http.StatusForbidden}},
		},
		"bad request": {
			"", "", errTailRequest, nil, []tailTestPoll{{"0", tailTestToken, http.StatusBadRequest}},
		},
		"retry outage": {
			tailTestLine, "HTTP 503", nil,
			[]string{tailTestFrom, "14"},
			[]tailTestPoll{
				{"14", tailTestToken, http.StatusServiceUnavailable},
				{"14", tailTestToken, http.StatusServiceUnavailable},
				{"14", "truncated response", http.StatusOK},
				{"14", tailTestEvent, http.StatusOK},
				{"15", "", 0},
			},
		},
		"cancel request": {"", "", nil, nil, []tailTestPoll{{"0", "", 0}}},
	} {
		t.Run(name, func(t *testing.T) {
			ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
			defer cancel()

			address, requests := tailTestServer(t, cancel, test.polls)
			t.Setenv(gatewayURLEnv, address)

			var stdout, stderr strings.Builder

			args := append([]string{"events", tailTestCommand, "-interval", "1ms"}, test.args...)
			err := run(ctx, &stdout, slog.NewTextHandler(&stderr, nil), args)

			if !errors.Is(err, test.failure) {
				t.Errorf("run error = %v, want %v", err, test.failure)
			}

			checkEqual(t, int(requests.Load()), len(test.polls))
			checkEqual(t, stdout.String(), test.stdout)

			if test.warning == "" {
				checkEqual(t, stderr.String(), "")
			} else {
				checkEqual(t, strings.Count(stderr.String(), "\n"), 1)
				checkEqual(t, strings.Contains(stderr.String(), test.warning), true)
			}

			diagnostics := fmt.Sprint(err, stderr.String())
			checkEqual(t, strings.Contains(diagnostics, tailTestToken), false)
			checkEqual(t, strings.Contains(diagnostics, tailTestQuery), false)
		})
	}
}

func tailTestServer(t *testing.T, cancel context.CancelFunc, polls []tailTestPoll) (string, *atomic.Int32) {
	t.Helper()

	var count atomic.Int32

	server := httptest.NewServer(http.HandlerFunc(func(response http.ResponseWriter, request *http.Request) {
		index := int(count.Add(1)) - 1
		if index >= len(polls) {
			t.Error("unexpected request")
			cancel()

			return
		}

		step := polls[index]

		if got := request.Method + " " + request.URL.Path; got != "GET /v1/events" {
			t.Errorf("got %s, want GET /v1/events", got)
		}

		if request.Header.Get("Authorization") != "Bearer "+tailTestToken {
			t.Error("missing bearer token")
		}

		values := request.URL.Query()
		values.Del("private")

		if got, want := values.Encode(), "after="+step.after; got != want {
			t.Errorf("got query %q, want %q", got, want)
		}

		if step.status == 0 {
			cancel()
			<-request.Context().Done()

			return
		}

		response.WriteHeader(step.status)

		_, err := io.WriteString(response, step.body)
		if err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(server.Close)

	return server.URL + "?" + tailTestQuery, &count
}

func TestEventsTailFlags(t *testing.T) {
	t.Setenv(gatewayURLEnv, "https://localhost")
	t.Setenv(gatewayTokenEnv, "")

	for _, test := range []struct {
		want error
		args []string
	}{
		{errTailUsage, nil},
		{errTailUsage, []string{"unknown"}},
		{errTailUsage, []string{tailTestCommand, tailTestFrom, "bad"}},
		{errTailUsage, []string{tailTestCommand, "-token", tailTestToken}},
		{errTailUsage, []string{tailTestCommand, "unexpected-argument"}},
		{errTailUsage, []string{tailTestCommand, "-interval", "0s"}},
		{errTailURL, []string{tailTestCommand, tailTestURL, "%?" + tailTestQuery}},
		{errTailURL, []string{tailTestCommand, tailTestURL, "/path"}},
		{errTailURL, []string{tailTestCommand, tailTestURL, "ftp://localhost"}},
		{errTailToken, []string{tailTestCommand}},
	} {
		err := run(t.Context(), io.Discard, slog.DiscardHandler, append([]string{eventsCommand}, test.args...))
		checkEqual(t, err, test.want)
	}
}

func TestEventsTailWriteError(t *testing.T) {
	t.Setenv(gatewayTokenEnv, tailTestToken)

	reader, writer := io.Pipe()
	checkEqual(t, reader.Close(), nil)

	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()

	address, _ := tailTestServer(t, cancel, []tailTestPoll{{"0", tailTestEvent, http.StatusOK}})
	err := run(
		ctx,
		writer,
		slog.DiscardHandler,
		[]string{eventsCommand, tailTestCommand, tailTestURL, address, tailTestFrom, "0"},
	)
	checkEqual(t, errors.Is(err, io.ErrClosedPipe), true)
}
