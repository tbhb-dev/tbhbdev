// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli_test

import (
	"bytes"
	"strings"
	"testing"

	"github.com/tbhb-dev/tbhbdev/factory/mcp/internal/cli"
)

func noEnv(string) string { return "" }

func TestRunRefusesBadInput(t *testing.T) {
	t.Parallel()

	tests := []struct {
		name    string
		message string
		args    []string
		want    int
	}{
		{name: "unknown flag", message: "flag provided but not defined", args: []string{"--nope"}, want: 2},
		{
			name:    "no nats url",
			message: "needs a session key and a NATS URL",
			args:    []string{"--session-key", "a"},
			want:    1,
		},
		{name: "no session key", message: "needs a session key", args: []string{"--nats-url", "nats://x"}, want: 1},
	}

	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			var stderr bytes.Buffer

			got := cli.Run(t.Context(), test.args, &stderr, noEnv)
			if got != test.want || !strings.Contains(stderr.String(), test.message) {
				t.Fatalf("Run = %d, stderr %q; want %d containing %q", got, stderr.String(), test.want, test.message)
			}
		})
	}
}
