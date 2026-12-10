// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package escalations_test

import (
	"context"
	"log/slog"
	"os"
	"path/filepath"
	"strconv"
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
type sink struct {
	sent  []map[string]string
	texts []string
}

func (s *sink) Notify(_ context.Context, meta map[string]string, content string) error {
	s.sent = append(s.sent, meta)
	s.texts = append(s.texts, content)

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

func poll(t *testing.T, dir string, src escalations.Source, out *sink) {
	t.Helper()

	pollAt(t, dir, src, out, &clock{now: start()})
}

func item(id int64, class string, answered bool) escalations.Item {
	return escalations.Item{ID: id, Time: start(), Class: class, Summary: "s", Answered: answered, Due: time.Time{}}
}

func TestResumeAtCursorPlusOneAcrossGap(t *testing.T) {
	t.Parallel()

	dir, out := t.TempDir(), new(sink)
	// Ids 3 and 4 are a gap.
	src := append(make(fakeSource, 0, 4), item(1, "page", false), item(2, "page", true), item(5, "page", false))

	poll(t, dir, src, out)

	if len(out.sent) != 1 || out.sent[0]["ids"] != "1,5" {
		t.Fatalf("first poll: %v", out.sent)
	}

	// A restart resumes at cursor plus 1: only the new item is sent, in its own class batch.
	poll(t, dir, append(src, item(6, "page", false)), out)

	if len(out.sent) != 2 || out.sent[1]["ids"] != "6" || out.sent[1]["class"] != "page" {
		t.Fatalf("resumed poll: %v", out.sent)
	}
}

func TestTwoProcessesShareCursorAndLog(t *testing.T) {
	t.Parallel()

	dir, first, second := t.TempDir(), new(sink), new(sink)
	src := fakeSource{item(1, "page", false)}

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
	src := escalations.FileSource{Path: path, Logger: slog.New(slog.DiscardHandler)}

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

func TestPageRepeatsHourlyAndIsMarkedOverdue(t *testing.T) {
	t.Parallel()

	dir, out := t.TempDir(), new(sink)
	page := item(1, "page", false)
	page.Due = start().Add(90 * time.Minute)
	src := fakeSource{page, item(2, "record", false), item(3, "update", false)}

	for _, minute := range []int{0, 30, 60, 119, 120} {
		pollAt(t, dir, src, out, at(minute))
	}

	// Records and updates never notify; the page goes at 0, 60 and 120, and is overdue only at 120.
	if len(out.sent) != 3 || strings.Contains(out.texts[1], "overdue") ||
		!strings.Contains(out.texts[2], "#1 s (overdue)") {
		t.Fatalf("sent %v %q", out.sent, out.texts)
	}
}

func TestDigestWindowSendsOnceAndOverdueJoinsNextDigestOnce(t *testing.T) {
	t.Parallel()

	dir, out := t.TempDir(), new(sink)
	first := item(1, "digest", false)
	first.Due = start().Add(25 * time.Minute)
	late := item(2, "digest", false)
	late.Time = start().Add(10 * time.Minute)
	src := append(make(fakeSource, 0, 4), first, late)

	// The first row opens a fixed window: nothing at 19 minutes, one digest of both items at 20.
	pollAt(t, dir, src, out, at(19))
	pollAt(t, dir, src, out, at(20))
	pollAt(t, dir, src, out, at(30))

	if len(out.sent) != 1 || out.sent[0]["ids"] != "1,2" {
		t.Fatalf("window: %v", out.sent)
	}

	// Item 1 is now past due and unanswered: it joins the next digest once, marked overdue.
	next := item(3, "digest", false)
	next.Time = at(40).now
	src = append(src, next)

	pollAt(t, dir, src, out, at(59))
	pollAt(t, dir, src, out, at(60))

	if len(out.sent) != 2 || out.sent[1]["ids"] != "1,3" || !strings.Contains(out.texts[1], "#1 s (overdue)") {
		t.Fatalf("overdue: %v %q", out.sent, out.texts)
	}

	again := item(4, "digest", false)
	again.Time = at(61).now

	pollAt(t, dir, append(src, again), out, at(81))

	if len(out.sent) != 3 || out.sent[2]["ids"] != "4" {
		t.Fatalf("overdue joined twice: %v", out.sent)
	}
}

func TestCeilingHoldsUntilASlotFreesAndOnlyAPageTakesTheFourth(t *testing.T) {
	t.Parallel()

	dir, out := t.TempDir(), new(sink)
	src := make(fakeSource, 0, 7)
	src = append(src, item(1, "page", false))

	// Three sends in the hour from new pages.
	for n, minute := range []int{0, 1, 2} {
		pollAt(t, dir, src, out, at(minute))
		src = append(src, item(int64(n+2), "page", false))
	}

	// A fourth new page is allowed. A fifth page and a digest are held at four sends.
	held := pollAt(t, dir, src, out, at(3))
	if len(held) != 0 || len(out.sent) != 4 {
		t.Fatalf("fourth page: %v %v", held, out.sent)
	}

	src = append(src, item(5, "page", false), item(6, "digest", false), item(7, "page", false))

	held = pollAt(t, dir, src, out, at(30))
	if len(held) != 3 || held[0].ID != 5 || held[2].ID != 6 || len(out.sent) != 4 {
		t.Fatalf("held: %+v %v", held, out.sent)
	}

	// At minute 61 the first send leaves the hour: the pages go, and the digest waits for fewer than three sends.
	held = pollAt(t, dir, src, out, at(61))
	if len(out.sent) != 5 || len(held) != 1 || held[0].ID != 6 {
		t.Fatalf("freed: %+v %v", held, out.sent)
	}
}

func TestElevenItemDigestShowsTenLinesAndKeepsAllIDs(t *testing.T) {
	t.Parallel()

	dir, out := t.TempDir(), new(sink)
	src := make(fakeSource, 0, 11)

	for id := int64(1); id <= 11; id++ {
		src = append(src, item(id, "digest", false))
	}

	pollAt(t, dir, src, out, at(20))

	root, err := os.OpenRoot(dir)
	if err != nil {
		t.Fatal(err)
	}

	defer func() { _ = root.Close() }()

	raw, err := root.ReadFile("send.jsonl")
	if err != nil || !strings.Contains(string(raw), `"ids":[1,2,3,4,5,6,7,8,9,10,11]`) ||
		len(strings.Split(out.texts[0], "\n")) != 11 || !strings.HasSuffix(out.texts[0], "and 1 more") {
		t.Fatalf("send row %q text %q: %v", raw, out.texts, err)
	}
}

// replaySource serves the arrivals that have happened by the fake clock; they are answered after their wait.
type replaySource struct {
	clk   *clock
	items []escalations.Item
	after []time.Duration
}

func (r replaySource) Items(_ context.Context, after int64) ([]escalations.Item, error) {
	var out []escalations.Item

	for n, it := range r.items {
		it.Answered = r.after[n] > 0 && !r.clk.now.Before(it.Time.Add(r.after[n]))
		if it.ID > after && !r.clk.now.Before(it.Time) {
			out = append(out, it)
		}
	}

	return out, nil
}

func atoi(t *testing.T, text string) int {
	t.Helper()

	value, err := strconv.Atoi(text)
	if err != nil {
		t.Fatal(err)
	}

	return value
}

func TestReplayOfADayOfArrivals(t *testing.T) {
	t.Parallel()

	raw, err := os.ReadFile("testdata/arrivals-24h.csv")
	if err != nil {
		t.Fatal(err)
	}

	clk := at(0)
	src := replaySource{clk: clk, items: nil, after: nil}

	// The first line is the header.
	for n, line := range strings.Split(strings.TrimSpace(string(raw)), "\n")[1:] {
		fields := strings.Split(line, ",")
		arrived, answered := atoi(t, fields[0]), atoi(t, fields[2])
		arrival := escalations.Item{
			ID: int64(n + 1), Time: start().Add(time.Duration(arrived) * time.Minute), Due: time.Time{},
			Class: fields[1], Summary: "s", Answered: false,
		}
		src.items, src.after = append(src.items, arrival), append(src.after, time.Duration(answered)*time.Minute)
	}

	dir, out, times := t.TempDir(), new(sink), []time.Time{}

	for ; clk.now.Before(start().Add(25 * time.Hour)); clk.now = clk.now.Add(time.Minute) {
		before := len(out.sent)

		pollAt(t, dir, src, out, clk)

		if len(out.sent) > before {
			times = append(times, clk.now)
		}
	}

	peak := 0

	for _, at := range times {
		count := 0

		for _, other := range times {
			if !other.After(at) && other.After(at.Add(-time.Hour)) {
				count++
			}
		}

		peak = max(peak, count)
	}

	if len(times) != 46 || peak != 3 {
		t.Fatalf("sends %d peak %d", len(times), peak)
	}
}
