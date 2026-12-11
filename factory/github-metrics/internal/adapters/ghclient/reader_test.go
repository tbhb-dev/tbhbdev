// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package ghclient_test

import (
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/support/githubapp/budget"

	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/adapters/ghclient"
	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/domain/reconcile"
)

func TestReaderGet(t *testing.T) {
	t.Parallel()

	tests := []struct {
		check  func(*testing.T, *reconcile.Response, error)
		name   string
		status int
	}{
		{func(t *testing.T, resp *reconcile.Response, err error) {
			t.Helper()

			if err != nil || string(resp.Body) != "[]" || resp.ETag != `"tag"` || resp.NotModified() {
				t.Errorf("resp = %+v, err = %v", resp, err)
			}
		}, "page", http.StatusOK},
		{func(t *testing.T, _ *reconcile.Response, err error) {
			t.Helper()

			status, ok := errors.AsType[*reconcile.StatusError](err)
			if !ok || status.Status != http.StatusUnauthorized {
				t.Errorf("err = %v, want a reconcile status error of 401", err)
			}
		}, "unauthorized", http.StatusUnauthorized},
	}

	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			server := httptest.NewTLSServer(http.HandlerFunc(func(resp http.ResponseWriter, _ *http.Request) {
				resp.Header().Set("ETag", `"tag"`)
				resp.WriteHeader(test.status)

				_, err := resp.Write([]byte("[]"))
				if err != nil {
					t.Error(err)
				}
			}))
			defer server.Close()

			client, err := ghclient.New(
				server.URL, server.Client().Transport,
				budget.New(ghclient.CollectorRates()), newTokens(), ghclient.NewETags(),
			)
			if err != nil {
				t.Fatal(err)
			}

			resp, err := ghclient.NewReader(client).Get(t.Context(), budget.Sweep, "repos/o/r")
			test.check(t, resp, err)
		})
	}
}

func TestReaderGetTranslatesSentinels(t *testing.T) {
	t.Parallel()

	client, err := ghclient.New(
		"https://127.0.0.1:1", nil,
		budget.New(ghclient.CollectorRates()), failingTokens{}, ghclient.NewETags(),
	)
	if err != nil {
		t.Fatal(err)
	}

	_, err = ghclient.NewReader(client).Get(t.Context(), budget.Sweep, "repos/o/r")
	if !errors.Is(err, reconcile.ErrTokenSource) {
		t.Errorf("err = %v, want reconcile.ErrTokenSource", err)
	}
}
