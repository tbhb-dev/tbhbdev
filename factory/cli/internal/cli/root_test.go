// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli_test

import (
	"bytes"
	"context"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cli"
)

func TestRootFailures(t *testing.T) {
	t.Parallel()

	cases := []struct {
		name string
		want string
		args []string
		code int
		stop bool
	}{
		{name: "canceled", args: []string{"--version", "--json"}, code: 2, want: "context canceled\n", stop: true},
		{
			name: "invalid flag",
			args: []string{"--does-not-exist"},
			code: 1,
			want: "flag provided but not defined: -does-not-exist\n",
			stop: false,
		},
	}

	for _, test := range cases {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			ctx := t.Context()
			if test.stop {
				interrupted, cancel := context.WithCancel(ctx)
				cancel()

				ctx = interrupted
			}

			var stdout, stderr bytes.Buffer

			code := cli.Run(ctx, test.args, &stdout, &stderr)
			if code != test.code || stdout.Len() != 0 || stderr.String() != test.want {
				t.Errorf("exit = %d, stdout = %q, stderr = %q; want exit %d and stderr %q",
					code, &stdout, &stderr, test.code, test.want,
				)
			}
		})
	}
}
