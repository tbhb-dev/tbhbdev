// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package escalations_test

import (
	"log/slog"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/tbhb-dev/tbhbdev/factory/mcp/internal/escalations"
)

func TestAckStopsNotifyInEveryKeyAndUnknownIDIsRefused(t *testing.T) {
	t.Parallel()

	dir, out := t.TempDir(), new(sink)
	src := escalations.FileSource{
		Path: filepath.Join(dir, "inbox.jsonl"), AnswersPath: filepath.Join(dir, "session-acks.jsonl"),
		Logger: slog.New(slog.DiscardHandler),
	}

	inbox := []byte("{\"id\":1,\"class\":\"page\"}\n{\"id\":2,\"class\":\"page\"}\n")

	err := os.WriteFile(src.Path, inbox, 0o600)
	if err != nil {
		t.Fatal(err)
	}

	tools := escalations.Toolset{Source: src}

	err = tools.Ack(t.Context(), 9, "")
	if err == nil || !strings.Contains(err.Error(), "open ids: [1 2]") {
		t.Fatalf("unknown id: %v", err)
	}

	err = tools.Ack(t.Context(), 1, "looking")
	if err != nil {
		t.Fatal(err)
	}

	// A key that never saw the items is told of the unanswered one only.
	_, err = escalations.New(escalations.Config{
		Source: src, Sender: out, Key: "other", Now: at(0).Now,
		StatePath: filepath.Join(dir, "state.json"), LogPath: filepath.Join(dir, "send.jsonl"),
	}).Poll(t.Context())
	if err != nil || len(out.sent) != 1 || out.sent[0]["ids"] != "2" {
		t.Fatalf("poll %v sent %v", err, out.sent)
	}
}
