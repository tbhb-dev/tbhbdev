// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli_test

import (
	"errors"
	"fmt"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cli"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/contentports"
)

func TestExitCodeMapsContentClasses(t *testing.T) {
	t.Parallel()

	cases := map[string]int{
		contentports.CodeInvalid: 3,
		contentports.CodeProse:   3,
		contentports.CodeSecret:  3,
		contentports.CodeAuth:    4,
		contentports.CodeTool:    1,
		contentports.CodeStale:   75,
	}

	for code, want := range cases {
		wrapped := fmt.Errorf("write: %w", &contentports.Error{Code: code, Cause: errors.New("boom")})

		if got := cli.ExitCode(wrapped); got != want {
			t.Errorf("%s: exit = %d, want %d", code, got, want)
		}
	}

	if got := cli.ExitCode(errors.New("plain")); got != 1 {
		t.Errorf("plain error: exit = %d, want 1", got)
	}
}
