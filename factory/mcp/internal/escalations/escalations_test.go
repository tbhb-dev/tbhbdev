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

// clock is a fake clock.
type clock struct{ now time.Time }

func (c *clock) Now() time.Time { return c.now }

func start() time.Time { return time.Date(2026, 12, 9, 8, 0, 0, 0, time.UTC) }

// pollAt polls at the fake clock's time and returns the held items.
func pollAt(t *testing.T, dir string, src escalations.Source, out *sink, clk *clock) []escalations.Item {
	t.Helper()

	held, err := escalations.New(escalations.Config{
		Source: src, Sender: out, Key: "k", Now: clk.Now,
		StatePath: filepath.Join(dir, "state.json"), LogPath: filepath.Join(dir, "send.jsonl"),
	}).Poll(t.Context())
	if err != nil {
		t.Fatal(err)
	}

	return held
}

func item(id int64, answered bool) escalations.Item {
	return escalations.Item{ID: id, Time: start(), Class: "page", Summary: "s", Answered: answered}
}

func TestResumeAtCursorPlusOneAcrossGap(t *testing.T) {
	t.Parallel()

	dir, out := t.TempDir(), new(sink)
	// Ids 3 and 4 are a gap.
	src := append(make(fakeSource, 0, 4), item(1, false), item(2, true), item(5, false))

	pollAt(t, dir, src, out, at(0))

	if len(out.sent) != 1 || out.sent[0]["ids"] != "1,5" {
		t.Fatalf("first poll: %v", out.sent)
	}

	// A restart resumes at cursor plus 1: only the new item is sent, in its own class batch.
	pollAt(t, dir, append(src, item(6, false)), out, at(0))

	if len(out.sent) != 2 || out.sent[1]["ids"] != "6" || out.sent[1]["class"] != "page" {
		t.Fatalf("resumed poll: %v", out.sent)
	}
}

func TestPollKeepsCursorFormatWithSeparateLock(t *testing.T) {
	t.Parallel()

	dir, out := t.TempDir(), new(sink)

	root, err := os.OpenRoot(dir)
	if err != nil {
		t.Fatal(err)
	}

	defer func() { _ = root.Close() }()

	// The first key is the cursor hash for the key used by pollAt.
	err = root.WriteFile("state.json", []byte(`{"8254c329a92850f6":2,"other":7}`), 0o600)
	if err != nil {
		t.Fatal(err)
	}

	pollAt(t, dir, fakeSource{item(2, false), item(3, true)}, out, at(0))

	if len(out.sent) != 0 {
		t.Fatalf("poll resent an item at or before the saved cursor: %v", out.sent)
	}

	state, err := root.ReadFile("state.json")
	if err != nil || string(state) != `{"8254c329a92850f6":3,"other":7}` {
		t.Fatalf("state = %q, err = %v", state, err)
	}

	lock, err := root.ReadFile("state.json.lock")
	if err != nil || len(lock) != 0 {
		t.Fatalf("lock file = %q, err = %v", lock, err)
	}
}

func TestTwoProcessesShareCursorAndLog(t *testing.T) {
	t.Parallel()

	dir, first, second := t.TempDir(), new(sink), new(sink)
	src := fakeSource{item(1, false)}

	pollAt(t, dir, src, first, at(0))
	pollAt(t, dir, src, second, at(0))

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
	log := string(raw)

	if err != nil || strings.Contains(log, `"key":"k"`) || !strings.Contains(log, `"class":"page","ids":[1]`) {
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
	src := escalations.FileSource{
		Path:        path,
		Logger:      slog.New(slog.DiscardHandler),
		AnswersPath: filepath.Join(filepath.Dir(path), "answers.jsonl"),
	}

	for body, want := range map[string]int64{
		"{\"id\":1}\nnot json\n{\"class\":\"page\"}\n{\"id\":2}\n": 2,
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

func at(minutes int) *clock { return &clock{now: start().Add(time.Duration(minutes) * time.Minute)} }

func TestCeilingHoldsUntilASlotFreesAndOnlyAPageTakesTheFourth(t *testing.T) {
	t.Parallel()

	dir, out := t.TempDir(), new(sink)
	src := make(fakeSource, 0, 7)
	src = append(src, item(1, false))

	// Three sends in the hour from new pages.
	for n, minute := range []int{0, 1, 2} {
		pollAt(t, dir, src, out, at(minute))
		src = append(src, item(int64(n+2), false))
	}

	// A fourth new page is allowed. Further new pages are held at four sends.
	held := pollAt(t, dir, src, out, at(3))
	if len(held) != 0 || len(out.sent) != 4 {
		t.Fatalf("fourth page: %v %v", held, out.sent)
	}

	src = append(src, item(5, false), item(6, false), item(7, false))

	held = pollAt(t, dir, src, out, at(30))
	if len(held) != 3 || held[0].ID != 5 || held[2].ID != 7 || len(out.sent) != 4 {
		t.Fatalf("held: %+v %v", held, out.sent)
	}

	// At minute 61 the first send leaves the hour, and the new pages go with the repeats that came due.
	held = pollAt(t, dir, src, out, at(61))
	if len(out.sent) != 5 || len(held) != 0 {
		t.Fatalf("freed: %+v %v", held, out.sent)
	}
}
