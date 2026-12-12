// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package sshtest provides a fake ssh program for factory tests.
//
// # Production callers
//
// None.
//
// # Test callers
//
// factory/support/ssh, factory/support/ssh/sshtest.
//
// # Planned consumers
//
// Tests of the Go ports that run system SSH through the ssh package.
package sshtest

import (
	"bytes"
	"fmt"
	"os"
	"path/filepath"
	"strconv"
	"testing"
)

// Program is an executable that records its arguments and exits with a chosen status.
type Program struct {
	t    testing.TB
	log  string
	Path string
}

// New writes a fake ssh into the test's temporary directory. Each call appends
// the argument count, then every argument, each ended by a NUL byte.
func New(tb testing.TB, status int) *Program {
	tb.Helper()

	dir := tb.TempDir()
	program := &Program{t: tb, log: filepath.Join(dir, "calls"), Path: filepath.Join(dir, "ssh")}
	script := fmt.Sprintf("#!/bin/sh\nprintf '%%s\\0' \"$#\" \"$@\" >>%s\nexit %d\n", shellQuote(program.log), status)

	// The fake must be executable.
	err := os.WriteFile(program.Path, []byte(script), 0o700) // #nosec G306
	if err != nil {
		tb.Fatal(err)
	}

	return program
}

// Calls returns the recorded argument lists in call order.
func (p *Program) Calls() [][]string {
	p.t.Helper()

	data, err := os.ReadFile(p.log)
	if err != nil {
		p.t.Fatal(err)
	}

	fields := bytes.Split(data, []byte{0})
	fields = fields[:len(fields)-1]

	var calls [][]string

	for len(fields) > 0 {
		count, convErr := strconv.Atoi(string(fields[0]))
		if convErr != nil || count >= len(fields) {
			p.t.Fatalf("malformed call log %q", data)
		}

		call := make([]string, count)
		for i := range call {
			call[i] = string(fields[1+i])
		}

		calls = append(calls, call)
		fields = fields[1+count:]
	}

	return calls
}

func shellQuote(s string) string {
	return "'" + string(bytes.ReplaceAll([]byte(s), []byte("'"), []byte(`'\''`))) + "'"
}
