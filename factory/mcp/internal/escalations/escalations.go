// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package escalations reads the session escalation inbox through a Source and
// sends channel notifications for it under a pacing ceiling, with a per-key cursor and a shared send log.
package escalations

import (
	"bufio"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"log/slog"
	"os"
	"slices"
	"strconv"
	"strings"
	"syscall"
	"time"
)

const (
	// fileMode keeps the state and log files private to the user.
	fileMode = 0o600

	classPage = "page"

	// otherLimit is the sends per rolling hour that a repeat may follow; a new page may be one more.
	otherLimit = 3
)

// Item is one row of the inbox.
type Item struct {
	Time     time.Time `json:"time"`
	Class    string    `json:"class"`
	Summary  string    `json:"summary"`
	ID       int64     `json:"id"`
	Answered bool      `json:"answered"`
}

// Source reads the inbox.
type Source interface {
	// Items returns the items with an id above after, in id order.
	Items(ctx context.Context, after int64) ([]Item, error)
}

// Sender sends one channel notification; *channel.Notifier is one.
type Sender interface {
	Notify(ctx context.Context, meta map[string]string, content string) error
}

// FileSource reads the inbox from a JSON lines file. It reads the file by path on every call, so it follows rotation.
type FileSource struct {
	Logger *slog.Logger
	Path   string
}

// Items implements Source. It logs and skips rows that are not valid items.
func (f FileSource) Items(ctx context.Context, after int64) ([]Item, error) {
	file, err := os.Open(f.Path)
	if errors.Is(err, fs.ErrNotExist) {
		return nil, nil
	}

	if err != nil {
		return nil, fmt.Errorf("open inbox: %w", err)
	}

	defer func() { _ = file.Close() }()

	var items []Item

	scanner := bufio.NewScanner(file)
	for scanner.Scan() {
		var item Item

		err = json.Unmarshal(scanner.Bytes(), &item)
		if err != nil || item.ID <= 0 {
			f.Logger.WarnContext(ctx, "skip invalid inbox row", "path", f.Path, "error", err)

			continue
		}

		if item.ID > after {
			items = append(items, item)
		}
	}

	err = scanner.Err()
	if err != nil {
		return nil, fmt.Errorf("read inbox: %w", err)
	}

	slices.SortFunc(items, func(a, b Item) int { return int(a.ID - b.ID) })

	return items, nil
}

// Row is one line of the send log: one notification and every id it covers.
type Row struct {
	Time  time.Time `json:"time"`
	Key   string    `json:"key"`
	Class string    `json:"class"`
	IDs   []int64   `json:"ids"`
}

// Config holds what an Inbox needs.
type Config struct {
	Source    Source
	Sender    Sender
	Now       func() time.Time // the clock; nil means time.Now
	Key       string
	StatePath string
	LogPath   string
	// AnswersPath is the answers file; an item with a row in it is never sent.
	AnswersPath string
}

// Inbox sends the inbox to one key. Processes that share the state and log files and the key share its cursor.
type Inbox struct {
	cfg  Config
	hash string
}

// New returns the Inbox for cfg. The log holds only a hash of the key.
func New(cfg Config) *Inbox {
	sum := sha256.Sum256([]byte(cfg.Key))

	return &Inbox{cfg: cfg, hash: hex.EncodeToString(sum[:8])}
}

// Poll sends what is due at the clock's time and returns the items it holds back for a free slot, for the heartbeat.
// An item that an inbox row or an answers row answers never sends.
// A page goes out at once and repeats hourly until answered.
// A rolling hour holds at most four sends in the shared log, and only a new page may be the fourth.
// Other classes never notify. The cursor stops before the first item that may still send,
// so a restart resumes at cursor plus 1. A failed send leaves the cursor, and the send log decides what is sent again.
func (i *Inbox) Poll(ctx context.Context) ([]Item, error) {
	var held []Item

	err := i.withCursor(func(cursor int64) (int64, error) {
		items, err := i.answeredItems(ctx, cursor)
		if err != nil {
			return cursor, err
		}

		sent, times, err := i.readLog()
		if err != nil {
			return cursor, err
		}

		now := i.now()

		if due, ok := sent.plan(items, now); ok {
			if recentCount(times, now) >= due.limit {
				held = due.items
			} else {
				err = i.send(ctx, due, now, sent)
				if err != nil {
					return cursor, err
				}
			}
		}

		return settled(items, cursor), nil
	})

	return held, err
}

// answeredItems reads the items above cursor and marks answered every one that the answers file answers.
func (i *Inbox) answeredItems(ctx context.Context, cursor int64) ([]Item, error) {
	items, err := i.cfg.Source.Items(ctx, cursor)
	if err != nil {
		return nil, fmt.Errorf("read inbox: %w", err)
	}

	answered, err := answeredIDs(i.cfg.AnswersPath, items)
	if err != nil {
		return nil, err
	}

	items = slices.Clone(items)
	for n := range items {
		items[n].Answered = answered[items[n].ID]
	}

	return items, nil
}

func (i *Inbox) now() time.Time {
	if i.cfg.Now == nil {
		return time.Now()
	}

	return i.cfg.Now()
}

// sendState is what the send log says about this key's items.
type sendState struct {
	last map[int64]time.Time
}

// readLog returns this key's send state and the times of every send in the shared log.
func (i *Inbox) readLog() (sendState, []time.Time, error) {
	sent := sendState{last: map[int64]time.Time{}}

	file, err := os.Open(i.cfg.LogPath)
	if errors.Is(err, fs.ErrNotExist) {
		return sent, nil, nil
	}

	if err != nil {
		return sent, nil, fmt.Errorf("open send log: %w", err)
	}

	defer func() { _ = file.Close() }()

	var times []time.Time

	scanner := bufio.NewScanner(file)
	for scanner.Scan() {
		var row Row

		if json.Unmarshal(scanner.Bytes(), &row) != nil {
			continue
		}

		times = append(times, row.Time)

		if row.Key == i.hash {
			sent.record(row)
		}
	}

	err = scanner.Err()
	if err != nil {
		return sent, nil, fmt.Errorf("read send log: %w", err)
	}

	return sent, times, nil
}

func (sent sendState) record(row Row) {
	for _, id := range row.IDs {
		sent.last[id] = row.Time
	}
}

// recentCount counts the sends in the hour up to now.
func recentCount(times []time.Time, now time.Time) int {
	return len(slices.DeleteFunc(slices.Clone(times), func(t time.Time) bool { return !t.After(now.Add(-time.Hour)) }))
}

// settled returns the cursor that stops before the first unanswered page, which may still repeat.
func settled(items []Item, cursor int64) int64 {
	for _, item := range items {
		if !item.Answered && item.Class == classPage {
			break
		}

		cursor = item.ID
	}

	return cursor
}

// notice is one notification that is due.
type notice struct {
	class string
	items []Item
	limit int
}

// plan returns the page notification due at now, if any.
func (sent sendState) plan(items []Item, now time.Time) (notice, bool) {
	pages, newPage := sent.pages(items, now)
	limit := otherLimit

	if newPage {
		limit++
	}

	return notice{class: classPage, items: pages, limit: limit}, len(pages) > 0
}

// pages returns the unanswered pages that are new or last sent an hour ago, and whether one is new.
func (sent sendState) pages(items []Item, now time.Time) ([]Item, bool) {
	var out []Item

	newPage := false

	for _, item := range items {
		last, wasSent := sent.last[item.ID]

		switch {
		case item.Answered || item.Class != classPage:
		case !wasSent:
			out, newPage = append(out, item), true
		case !now.Before(last.Add(time.Hour)):
			out = append(out, item)
		}
	}

	return out, newPage
}

// send notifies for the notice and appends the send row.
func (i *Inbox) send(ctx context.Context, due notice, now time.Time, sent sendState) error {
	ids, lines := make([]string, 0, len(due.items)), make([]string, 0, len(due.items))
	row := Row{Time: now, Key: i.hash, Class: due.class, IDs: make([]int64, 0, len(due.items))}

	for _, item := range due.items {
		idText := strconv.FormatInt(item.ID, 10)
		ids, row.IDs = append(ids, idText), append(row.IDs, item.ID)

		lines = append(lines, "#"+idText+" "+item.Summary)
	}

	meta := map[string]string{"class": due.class, "ids": strings.Join(ids, ",")}

	err := i.cfg.Sender.Notify(ctx, meta, strings.Join(lines, "\n"))
	if err != nil {
		return fmt.Errorf("send %s: %w", due.class, err)
	}

	file, err := os.OpenFile(i.cfg.LogPath, os.O_APPEND|os.O_CREATE|os.O_WRONLY, fileMode)
	if err != nil {
		return fmt.Errorf("open send log: %w", err)
	}

	defer func() { _ = file.Close() }()

	line, err := json.Marshal(row)
	if err != nil {
		return fmt.Errorf("encode send row: %w", err)
	}

	_, err = file.Write(append(line, '\n'))
	if err != nil {
		return fmt.Errorf("write send log: %w", err)
	}

	sent.record(row)

	return nil
}

// withCursor runs update with the key's cursor while it holds the state file lock, and stores the cursor it returns.
func (i *Inbox) withCursor(update func(cursor int64) (int64, error)) error {
	file, err := os.OpenFile(i.cfg.StatePath, os.O_RDWR|os.O_CREATE, fileMode)
	if err != nil {
		return fmt.Errorf("open state: %w", err)
	}

	defer func() { _ = file.Close() }()

	err = syscall.Flock(int(file.Fd()), syscall.LOCK_EX)
	if err != nil {
		return fmt.Errorf("lock state: %w", err)
	}

	cursors := map[string]int64{}

	err = json.NewDecoder(file).Decode(&cursors)
	if err != nil && !errors.Is(err, io.EOF) {
		return fmt.Errorf("read state: %w", err)
	}

	next, updateErr := update(cursors[i.hash])
	if next == cursors[i.hash] {
		return updateErr
	}

	cursors[i.hash] = next

	data, err := json.Marshal(cursors)
	if err == nil {
		err = file.Truncate(0)
	}

	if err == nil {
		_, err = file.WriteAt(data, 0)
	}

	return errors.Join(updateErr, err)
}
