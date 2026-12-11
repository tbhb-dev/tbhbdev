// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package parked_test

import (
	"bytes"
	"context"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/support/output"

	"go.tbhb.dev/tbhbdev/factory/dispatcher/internal/cmd/parked"
	"go.tbhb.dev/tbhbdev/factory/dispatcher/internal/domain/route"
)

const rule = "picker"

func TestListPassesTheRuleAndPrintsTheRedactedError(t *testing.T) {
	t.Parallel()

	var stdout, stderr bytes.Buffer

	writer, err := output.Resolve(
		nil,
		output.Plain,
		nil,
		output.Streams{Stdout: &stdout, Stderr: &stderr, StdinTTY: false, StdoutTTY: false, StderrTTY: false},
	)
	if err != nil {
		t.Fatal(err)
	}

	var gotURL, gotCreds, gotRule string

	list := func(_ context.Context, url, creds, rule string) ([]route.ParkRecord, error) {
		gotURL, gotCreds, gotRule = url, creds, rule

		return []route.ParkRecord{{Seq: 7, Rule: rule, Error: "temporal rejected the call"}}, nil
	}

	cmd := parked.NewCmd(t.Context(), list, &writer)
	cmd.SetArgs([]string{"list", "--nats-url", "nats://bus", "--creds", "user.creds", "--rule", rule})

	err = cmd.Execute()
	if err != nil {
		t.Fatal(err)
	}

	if gotURL != "nats://bus" || gotCreds != "user.creds" || gotRule != rule {
		t.Fatalf("lister got %q %q %q", gotURL, gotCreds, gotRule)
	}

	if want := "7\t" + rule + "\ttemporal rejected the call\n"; stdout.String() != want {
		t.Fatalf("stdout = %q, want %q", stdout.String(), want)
	}
}
