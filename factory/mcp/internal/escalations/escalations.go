// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package escalations reads the session escalation inbox through a Source and
// sends channel notifications for it, with a per-key cursor and a shared send log.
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

// fileMode keeps the state and log files private to the user.
const fileMode = 0o600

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

// Poll sends the items above the key's cursor that no answers row or inbox row answers, one notification per class,
// then moves the cursor.
// A restart resumes at cursor plus 1. A failed send leaves the cursor, so the batch is sent again.
func (i *Inbox) Poll(ctx context.Context) error {
	return i.withCursor(func(cursor int64) (int64, error) {
		items, err := i.cfg.Source.Items(ctx, cursor)
		if err != nil {
			return cursor, fmt.Errorf("read inbox: %w", err)
		}

		if len(items) == 0 {
			return cursor, nil
		}

		answered, err := answeredIDs(i.cfg.AnswersPath, items)
		if err != nil {
			return cursor, err
		}

		for _, class := range classes(items) {
			batch := slices.DeleteFunc(slices.Clone(items), func(item Item) bool {
				return answered[item.ID] || item.Class != class
			})

			err = i.send(ctx, class, batch)
			if err != nil {
				return cursor, err
			}
		}

		return items[len(items)-1].ID, nil
	})
}

// send notifies for items and appends the send row.
func (i *Inbox) send(ctx context.Context, class string, items []Item) error {
	if len(items) == 0 {
		return nil
	}

	ids, lines := make([]string, 0, len(items)), make([]string, 0, len(items))
	row := Row{Time: time.Now(), Key: i.hash, Class: class, IDs: make([]int64, 0, len(items))}

	for _, item := range items {
		id := strconv.FormatInt(item.ID, 10)
		ids, row.IDs = append(ids, id), append(row.IDs, item.ID)
		lines = append(lines, "#"+id+" "+item.Summary)
	}

	meta := map[string]string{"class": class, "ids": strings.Join(ids, ",")}

	err := i.cfg.Sender.Notify(ctx, meta, strings.Join(lines, "\n"))
	if err != nil {
		return fmt.Errorf("send %s: %w", class, err)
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

// classes returns the classes of items in order of first appearance.
func classes(items []Item) []string {
	var out []string

	for _, item := range items {
		if !slices.Contains(out, item.Class) {
			out = append(out, item.Class)
		}
	}

	return out
}
