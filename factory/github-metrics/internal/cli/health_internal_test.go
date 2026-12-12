// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"bytes"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestHealthcheckDiagnostics(t *testing.T) {
	t.Parallel()

	unreachable := httptest.NewUnstartedServer(nil)
	closedAddr := unreachable.Listener.Addr().String()
	unreachable.Close()

	unhealthy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusServiceUnavailable)
	}))
	t.Cleanup(unhealthy.Close)

	healthy := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) {}))
	t.Cleanup(healthy.Close)

	tests := []struct {
		name     string
		addr     string
		wantDiag string
		wantCode int
	}{
		{name: "healthy", addr: healthy.Listener.Addr().String(), wantCode: 0, wantDiag: ""},
		{name: "unreachable", addr: closedAddr, wantCode: 1, wantDiag: "health check"},
		{name: "unhealthy", addr: unhealthy.Listener.Addr().String(), wantCode: 1, wantDiag: "503"},
		{name: "bad address", addr: "not an address", wantCode: 1, wantDiag: "listen address"},
	}

	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			var stderr bytes.Buffer

			code := runHealthcheck(t.Context(), test.addr, &stderr)
			if code != test.wantCode {
				t.Errorf("runHealthcheck(%q) = %d, want %d", test.addr, code, test.wantCode)
			}

			got := stderr.String()
			if test.wantDiag == "" && got != "" {
				t.Errorf("diagnostic = %q, want none", got)
			}

			if !strings.Contains(got, test.wantDiag) {
				t.Errorf("diagnostic = %q, want it to contain %q", got, test.wantDiag)
			}
		})
	}
}
