// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package session

import (
	"bytes"
	"context"
	"log/slog"
	"strings"
	"testing"
)

func TestContextLoggerReceivesRunnerRecords(t *testing.T) {
	t.Parallel()

	var output bytes.Buffer

	logger := slog.New(slog.NewTextHandler(&output, nil))
	ctx := WithLogger(context.Background(), logger)

	if loggerFrom(ctx) != logger {
		t.Fatal("loggerFrom did not return the logger stored in the context")
	}

	fixtureValue := setup(t, vendorClaude)
	state := (Runner{sys: testSystem(), Options: fixtureValue.options, Clock: fixtureValue.clock}).begin(ctx)
	state.logEnd(1, reasonChildExit)

	for _, want := range []string{"session started", "session failed", "reason=" + reasonChildExit} {
		if !strings.Contains(output.String(), want) {
			t.Fatalf("log output %q lacks %q", output.String(), want)
		}
	}
}
