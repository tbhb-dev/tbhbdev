// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"bytes"
	"encoding/json"
	"strings"
	"testing"
)

func TestRunFailureStatus(t *testing.T) {
	configDir := t.TempDir()
	t.Setenv("XDG_CONFIG_HOME", configDir)
	t.Setenv("XDG_CONFIG_DIRS", configDir)
	t.Setenv("TBHBDEV_API_DATABASE_URL_FILE", "")

	cases := []struct {
		name    string
		args    []string
		code    string
		message string
	}{
		{
			name: "missing command", args: []string{"--json"},
			code: "usage", message: "a command is required",
		},
		{
			name: "serve without a database URL file", args: []string{"serve", "--json"},
			code: "config", message: "database URL file is required",
		},
		{
			name: "healthcheck failure", args: []string{"healthcheck", "--listen", "invalid", "--json"},
			code: "failure", message: "parse listen address",
		},
	}
	for _, testCase := range cases {
		t.Run(testCase.name, func(t *testing.T) {
			const failureStatus = 1

			var stdout, stderr bytes.Buffer
			if got := Run(t.Context(), testCase.args, &stdout, &stderr).Int(); got != failureStatus {
				t.Errorf("exit status = %d, want %d", got, failureStatus)
			}
			var diagnostic struct {
				Code      string `json:"code"`
				Message   string `json:"message"`
				ExitClass int    `json:"exit_class"`
			}
			if err := json.Unmarshal(stderr.Bytes(), &diagnostic); err != nil {
				t.Fatalf("invalid JSON diagnostic %q: %v", stderr.String(), err)
			}
			if diagnostic.Code != testCase.code || diagnostic.ExitClass != failureStatus || !strings.Contains(diagnostic.Message, testCase.message) {
				t.Errorf("diagnostic = %+v, want code %q, exit class %d and message containing %q",
					diagnostic, testCase.code, failureStatus, testCase.message)
			}
		})
	}
}
