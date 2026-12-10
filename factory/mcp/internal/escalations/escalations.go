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

	classPage   = "page"
	classDigest = "digest"

	digestWindow = 20 * time.Minute
	// otherLimit is the sends per rolling hour that a repeat or a digest may follow; a new page may be one more.
	otherLimit = 3
	// maxLines is the most item lines in one notification.
	maxLines = 10
)

// Item is one row of the inbox.
type Item struct {
	Time     time.Time `json:"time"`
	Due      time.Time `json:"due"`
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
	Time    time.Time `json:"time"`
	Key     string    `json:"key"`
	Class   string    `json:"class"`
	IDs     []int64   `json:"ids"`
	Overdue []int64   `json:"overdue,omitempty"` // the ids the notification marked overdue
}

// Config holds what an Inbox needs.
type Config struct {
	Source    Source
	Sender    Sender
	Now       func() time.Time // the clock; nil means time.Now
	Key       string
	StatePath string
	LogPath   string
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
// A page goes out at once and repeats hourly until answered. The first unsent digest item opens a fixed window,
// and the window then sends its unanswered items. A rolling hour holds at most four sends in the shared log,
// and only a new page may be the fourth. Other classes never notify.
// The cursor stops before the first item that may still send, so a restart resumes at cursor plus 1.
// A failed send leaves the cursor, and the send log decides what is sent again.
func (i *Inbox) Poll(ctx context.Context) ([]Item, error) {
	var held []Item

	err := i.withCursor(func(cursor int64) (int64, error) {
		items, err := i.cfg.Source.Items(ctx, cursor)
		if err != nil {
			return cursor, fmt.Errorf("read inbox: %w", err)
		}

		sent, times, err := i.readLog()
		if err != nil {
			return cursor, err
		}

		now := i.now()

		for _, due := range sent.plan(items, now) {
			if recentCount(times, now) >= due.limit {
				held = append(held, due.items...)

				continue
			}

			err = i.send(ctx, due, now, sent)
			if err != nil {
				return cursor, err
			}

			times = append(times, now)
		}

		return sent.settled(items, cursor), nil
	})

	return held, err
}

func (i *Inbox) now() time.Time {
	if i.cfg.Now == nil {
		return time.Now()
	}

	return i.cfg.Now()
}

// sendState is what the send log says about this key's items.
type sendState struct {
	last    map[int64]time.Time
	overdue map[int64]bool
}

// readLog returns this key's send state and the times of every send in the shared log.
func (i *Inbox) readLog() (sendState, []time.Time, error) {
	sent := sendState{last: map[int64]time.Time{}, overdue: map[int64]bool{}}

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

	for _, id := range row.Overdue {
		sent.overdue[id] = true
	}
}

// recentCount counts the sends in the hour up to now.
func recentCount(times []time.Time, now time.Time) int {
	return len(slices.DeleteFunc(slices.Clone(times), func(t time.Time) bool { return !t.After(now.Add(-time.Hour)) }))
}

// pending reports whether item may still send.
func (sent sendState) pending(item Item) bool {
	_, wasSent := sent.last[item.ID]

	switch {
	case item.Answered:
		return false
	case item.Class == classPage:
		return true
	case item.Class == classDigest:
		return !wasSent || (!item.Due.IsZero() && !sent.overdue[item.ID])
	}

	return false
}

// settled returns the cursor that stops before the first item that may still send.
func (sent sendState) settled(items []Item, cursor int64) int64 {
	for _, item := range items {
		if sent.pending(item) {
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

// plan returns the notifications due at now, pages first.
func (sent sendState) plan(items []Item, now time.Time) []notice {
	var out []notice

	if pages, newPage := sent.pages(items, now); len(pages) > 0 {
		out = append(out, notice{class: classPage, items: pages, limit: otherLimit + btoi(newPage)})
	}

	if digest := sent.digest(items, now); len(digest) > 0 {
		out = append(out, notice{class: classDigest, items: digest, limit: otherLimit})
	}

	return out
}

func btoi(b bool) int {
	if b {
		return 1
	}

	return 0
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

// digest returns the digest items to send once the window of the first unsent one has run, with the overdue ones.
func (sent sendState) digest(items []Item, now time.Time) []Item {
	var fresh, overdue []Item

	opened := now

	for _, item := range items {
		_, wasSent := sent.last[item.ID]

		switch {
		case item.Answered || item.Class != classDigest:
		case !wasSent:
			fresh = append(fresh, item)
			if item.Time.Before(opened) {
				opened = item.Time
			}
		case item.Due.Before(now) && !item.Due.IsZero() && !sent.overdue[item.ID]:
			overdue = append(overdue, item)
		}
	}

	if len(fresh) == 0 || now.Before(opened.Add(digestWindow)) {
		return nil
	}

	return append(overdue, fresh...)
}

// send notifies for the notice and appends the send row.
// A notification shows at most maxLines lines, and the row keeps every id.
func (i *Inbox) send(ctx context.Context, due notice, now time.Time, sent sendState) error {
	ids, lines := make([]string, 0, len(due.items)), make([]string, 0, maxLines+1)
	row := Row{Time: now, Key: i.hash, Class: due.class, IDs: make([]int64, 0, len(due.items)), Overdue: nil}

	for index, item := range due.items {
		idText := strconv.FormatInt(item.ID, 10)
		ids, row.IDs = append(ids, idText), append(row.IDs, item.ID)

		late := !item.Due.IsZero() && now.After(item.Due)
		if late {
			row.Overdue = append(row.Overdue, item.ID)
		}

		if index < maxLines {
			line := "#" + idText + " " + item.Summary
			if late {
				line += " (overdue)"
			}

			lines = append(lines, line)
		}
	}

	if len(due.items) > maxLines {
		lines = append(lines, fmt.Sprintf("and %d more", len(due.items)-maxLines))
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
