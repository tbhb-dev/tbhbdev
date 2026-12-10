// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package sshtest_test

import (
	"errors"
	"os/exec"
	"slices"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/support/ssh/sshtest"
)

var _ error = (*exec.ExitError)(nil)

func TestProgramRecordsArgumentsAndStatus(t *testing.T) {
	t.Parallel()

	program := sshtest.New(t, 3)

	for _, args := range [][]string{{"one", "two words"}, {}, {"", "line\nbreak"}} {
		// #nosec G204 -- The program is the fake this test just wrote.
		err := exec.CommandContext(t.Context(), program.Path, args...).Run()
		exit, ok := errors.AsType[*exec.ExitError](err)

		if !ok || exit.ExitCode() != 3 {
			t.Fatalf("run error = %v, want status 3", err)
		}
	}

	calls := program.Calls()
	if len(calls) != 3 || !slices.Equal(calls[0], []string{"one", "two words"}) ||
		len(calls[1]) != 0 || !slices.Equal(calls[2], []string{"", "line\nbreak"}) {
		t.Errorf("calls = %q", calls)
	}
}
