// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package escalations_test

import (
	"context"
	"log/slog"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/mcp/internal/escalations"
)

// fakeSource serves a fixed item list.
type fakeSource []escalations.Item

func (f fakeSource) Items(_ context.Context, after int64) ([]escalations.Item, error) {
	out := make([]escalations.Item, 0, len(f))

	for _, item := range f {
		if item.ID > after {
			out = append(out, item)
		}
	}

	return out, nil
}

// sink records the notifications it is sent.
type sink struct{ sent []map[string]string }

func (s *sink) Notify(_ context.Context, meta map[string]string, _ string) error {
	s.sent = append(s.sent, meta)

	return nil
}

func poll(t *testing.T, dir string, src escalations.Source, out *sink) {
	t.Helper()

	err := escalations.New(escalations.Config{
		Source:      src,
		Sender:      out,
		Key:         "k",
		StatePath:   filepath.Join(dir, "state.json"),
		LogPath:     filepath.Join(dir, "send.jsonl"),
		AnswersPath: filepath.Join(dir, "session-acks.jsonl"),
	}).Poll(t.Context())
	if err != nil {
		t.Fatal(err)
	}
}

func item(id int64, class string, answered bool) escalations.Item {
	return escalations.Item{ID: id, Time: time.Now(), Class: class, Summary: "s", Answered: answered}
}

func TestResumeAtCursorPlusOneAcrossGap(t *testing.T) {
	t.Parallel()

	dir, out := t.TempDir(), new(sink)
	// Ids 3 and 4 are a gap.
	src := append(make(fakeSource, 0, 4), item(1, "q", false), item(2, "q", true), item(5, "q", false))

	poll(t, dir, src, out)

	if len(out.sent) != 1 || out.sent[0]["ids"] != "1,5" {
		t.Fatalf("first poll: %v", out.sent)
	}

	// A restart resumes at cursor plus 1: only the new item is sent, in its own class batch.
	poll(t, dir, append(src, item(6, "r", false)), out)

	if len(out.sent) != 2 || out.sent[1]["ids"] != "6" || out.sent[1]["class"] != "r" {
		t.Fatalf("resumed poll: %v", out.sent)
	}
}

func TestTwoProcessesShareCursorAndLog(t *testing.T) {
	t.Parallel()

	dir, first, second := t.TempDir(), new(sink), new(sink)
	src := fakeSource{item(1, "q", false)}

	poll(t, dir, src, first)
	poll(t, dir, src, second)

	if len(first.sent) != 1 || len(second.sent) != 0 {
		t.Fatalf("one key sent twice: %v %v", first.sent, second.sent)
	}

	// The send row holds the key hash, never the key, and every id the notification covers.
	root, err := os.OpenRoot(dir)
	if err != nil {
		t.Fatal(err)
	}

	defer func() { _ = root.Close() }()

	raw, err := root.ReadFile("send.jsonl")
	if err != nil || strings.Contains(string(raw), `"k"`) || !strings.Contains(string(raw), `"class":"q","ids":[1]`) {
		t.Fatalf("send log %q: %v", raw, err)
	}

	info, err := os.Stat(filepath.Join(dir, "state.json"))
	if err != nil || info.Mode().Perm() != 0o600 {
		t.Fatalf("state file: %v %v", err, info)
	}
}

func TestFileSourceSkipsInvalidRowsAndFollowsRotation(t *testing.T) {
	t.Parallel()

	path := filepath.Join(t.TempDir(), "inbox.jsonl")
	src := escalations.FileSource{Path: path, Logger: slog.New(slog.DiscardHandler)}

	for body, want := range map[string]int64{
		"{\"id\":1}\nnot json\n{\"class\":\"q\"}\n{\"id\":2}\n": 2,
		"{\"id\":3}\n": 3, // rotation replaces the file; the next read follows it
	} {
		err := os.WriteFile(path, []byte(body), 0o600)
		if err != nil {
			t.Fatal(err)
		}

		got, err := src.Items(t.Context(), want-1)
		if err != nil || len(got) != 1 || got[0].ID != want {
			t.Fatalf("items: %v %+v", err, got)
		}
	}
}
