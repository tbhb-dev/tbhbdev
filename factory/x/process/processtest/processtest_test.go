// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package processtest_test

import (
	"bytes"
	"errors"
	"reflect"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/x/process"
	"go.tbhb.dev/tbhbdev/factory/x/process/processtest"
)

func TestFakeRecordsArgumentsAndStreams(t *testing.T) {
	t.Parallel()

	errBoom := errors.New("boom")
	fake := &processtest.Fake{Stdout: "out", Stderr: "err", Err: errBoom}

	var stdout, stderr bytes.Buffer

	err := fake.Run(t.Context(), process.Command{
		Name:   "git",
		Args:   []string{"status", "--short"},
		Dir:    "/work",
		Env:    []string{"A=b"},
		Stdin:  strings.NewReader("in"),
		Stdout: &stdout,
		Stderr: &stderr,
	})

	if !errors.Is(err, errBoom) {
		t.Errorf("Run() error = %v, want %v", err, errBoom)
	}

	if stdout.String() != "out" || stderr.String() != "err" {
		t.Errorf("streams = %q, %q, want %q, %q", stdout.String(), stderr.String(), "out", "err")
	}

	want := []processtest.Call{{
		Name: "git", Args: []string{"status", "--short"}, Dir: "/work", Env: []string{"A=b"}, Stdin: "in",
	}}
	if got := fake.Calls(); !reflect.DeepEqual(want, got) {
		t.Errorf("Calls() = %+v, want %+v", got, want)
	}
}

func TestFakeAcceptsNilStreams(t *testing.T) {
	t.Parallel()

	fake := &processtest.Fake{Stdout: "out"}

	err := fake.Run(t.Context(), process.Command{Name: "gh"})
	if err != nil {
		t.Errorf("Run() error = %v, want nil", err)
	}

	if got := len(fake.Calls()); got != 1 {
		t.Errorf("len(Calls()) = %d, want 1", got)
	}
}
