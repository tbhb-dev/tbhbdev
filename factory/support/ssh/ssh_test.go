// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package ssh_test

import (
	"bytes"
	"slices"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/support/ssh"
	"go.tbhb.dev/tbhbdev/factory/support/ssh/sshtest"
)

const host = "host"

func TestRunPassesAliasAndRemoteStatus(t *testing.T) {
	t.Parallel()

	for _, status := range []int{0, 1, 17, 255} {
		program := sshtest.New(t, status)
		client := ssh.Client{Path: program.Path, Runner: nil}

		var stdout bytes.Buffer

		got, err := client.Run(t.Context(), ssh.Request{
			Destination: "lab-alias", Remote: []string{"true"},
			Stdin: nil, Stdout: &stdout, Stderr: nil,
		})
		if err != nil || got != status {
			t.Errorf("Run = %d, %v, want status %d", got, err, status)
		}

		calls := program.Calls()
		if len(calls) != 1 || !slices.Equal(calls[0], []string{"--", "lab-alias", "true"}) {
			t.Errorf("ssh argv = %q, want the alias unchanged after --", calls)
		}
	}
}

func TestRunQuotesRemoteCommand(t *testing.T) {
	t.Parallel()

	program := sshtest.New(t, 0)
	client := ssh.Client{Path: program.Path, Runner: nil}

	_, err := client.Run(t.Context(), ssh.Request{
		Destination: host,
		Remote:      []string{"echo", "two words", "$HOME; *", "it's", ""},
		Stdin:       nil, Stdout: nil, Stderr: nil,
	})
	if err != nil {
		t.Fatal(err)
	}

	want := []string{"--", host, `echo 'two words' '$HOME; *' 'it'\''s' ''`}

	calls := program.Calls()
	if len(calls) != 1 || !slices.Equal(calls[0], want) {
		t.Errorf("ssh argv = %q, want %q", calls, [][]string{want})
	}
}

func TestRunWithoutRemoteCommand(t *testing.T) {
	t.Parallel()

	program := sshtest.New(t, 0)

	_, err := (ssh.Client{Path: program.Path, Runner: nil}).Run(t.Context(), ssh.Request{
		Destination: host, Remote: nil, Stdin: nil, Stdout: nil, Stderr: nil,
	})
	if err != nil {
		t.Fatal(err)
	}

	if calls := program.Calls(); len(calls) != 1 || !slices.Equal(calls[0], []string{"--", host}) {
		t.Errorf("ssh argv = %q, want only the destination", calls)
	}
}

func TestRunStartFailure(t *testing.T) {
	t.Parallel()

	got, err := (ssh.Client{Path: "/nonexistent/ssh", Runner: nil}).Run(t.Context(), ssh.Request{
		Destination: host, Remote: nil, Stdin: nil, Stdout: nil, Stderr: nil,
	})
	if err == nil || got != -1 {
		t.Errorf("Run = %d, %v, want -1 and an error", got, err)
	}
}
