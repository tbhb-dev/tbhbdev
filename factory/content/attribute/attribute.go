// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package attribute is the attribute stage of the write path. It adds the
// attribution trailers to a body, keeps the live
// trailers of the target, and refuses a draft that carries trailers of its own.
package attribute

import (
	"bytes"
	"cmp"
	"context"
	"errors"
	"fmt"
	"regexp"
	"slices"
	"strings"

	"go.tbhb.dev/tbhbdev/factory/content/doc"
)

const (
	generatedKey = "Generated-by"
	// OpenedKey is the key of the line that names the opener of a pull request.
	OpenedKey = "Opened-by"
)

// ErrDraftTrailer reports a draft that holds an attribution trailer. Only the
// stage writes trailers, from the live facts.
var ErrDraftTrailer = errors.New("attribute: a draft must not carry attribution trailers")

var draftTrailer = regexp.MustCompile(`(?im)^(?:Generated-by|Assisted-by|Opened-by):`)

// Trailer is one attribution line: a key such as "Generated-by" and its value.
type Trailer struct {
	Key   string
	Value string
}

// Identity names the agent posting the write.
type Identity interface {
	// Posting returns the posting agent's trailer, or false for a human.
	Posting(ctx context.Context) (Trailer, bool, error)
}

// TrailerSource reads the trailers that are live on the target.
type TrailerSource interface {
	Live(ctx context.Context) ([]Trailer, error)
}

// Ports are the outside facts the stage reads.
type Ports struct {
	Identity Identity
	Trailers TrailerSource
}

// Apply returns d with the merged trailers added at its end. Each value
// appears once, Generated-by over Assisted-by and ahead of it, and the posting
// agent joins as Assisted-by when absent. d is not changed.
func Apply(ctx context.Context, d *doc.Document, ports Ports) (*doc.Document, error) {
	text := d.Render()
	if draftTrailer.Match(text) {
		return nil, ErrDraftTrailer
	}

	posting, hasPosting, err := ports.Identity.Posting(ctx)
	if err != nil {
		return nil, fmt.Errorf("attribute: identity: %w", err)
	}

	live, err := ports.Trailers.Live(ctx)
	if err != nil {
		return nil, fmt.Errorf("attribute: trailers: %w", err)
	}

	if hasPosting {
		live = append(live, Trailer{Key: "Assisted-by", Value: posting.Value})
	}

	if block := merge(live); len(block) > 0 {
		lines := make([]string, len(block))
		for n, line := range block {
			lines[n] = line.Key + ": " + line.Value
		}

		text = paragraph(text, strings.Join(lines, "\n"))
	}

	return doc.Parse(text, doc.Markdown), nil
}

// merge keeps each value once, Generated-by over Assisted-by, and puts the
// Opened-by lines first, then the Generated-by lines. An Opened-by line keeps its value even when
// another line has it. Each value keeps the place of its first line.
func merge(trailers []Trailer) []Trailer {
	merged := make([]Trailer, 0, len(trailers))

	for _, next := range trailers {
		found := slices.IndexFunc(merged, func(m Trailer) bool {
			return m.Value == next.Value && m.Key != OpenedKey && next.Key != OpenedKey
		})

		switch {
		case found < 0:
			merged = append(merged, next)
		case next.Key == generatedKey:
			merged[found].Key = generatedKey
		}
	}

	slices.SortStableFunc(merged, func(a, b Trailer) int {
		return cmp.Compare(rank(a), rank(b))
	})

	return merged
}

const (
	rankOpened = iota
	rankGenerated
	rankOther
)

func rank(line Trailer) int {
	switch line.Key {
	case OpenedKey:
		return rankOpened
	case generatedKey:
		return rankGenerated
	default:
		return rankOther
	}
}

// paragraph appends line as a paragraph of its own. A final record block stays
// last: the paragraph goes before it.
func paragraph(text []byte, line string) []byte {
	prose, record, ok := doc.CutRecord(string(text))
	if !ok {
		return slices.Concat(bytes.TrimRight(text, "\r\n"), []byte("\n\n"+line+"\n"))
	}

	head := strings.TrimRight(prose, "\r\n")
	if head != "" {
		head += "\n\n"
	}

	return []byte(head + line + "\n\n" + record)
}
