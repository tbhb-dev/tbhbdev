// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package attribute is the attribute stage of the write path. It adds the
// journal's marker and the attribution trailers to a body, keeps the trailers
// live on the target, and refuses a draft that carries trailers of its own.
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

const generatedKey = "Generated-by"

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

// Journal reserves the receipt marker of the write.
type Journal interface {
	// Receipt returns the marker to place in the body, or the zero Marker for
	// none.
	Receipt(ctx context.Context) (doc.Marker, error)
}

// Ports are the outside facts the stage reads.
type Ports struct {
	Identity Identity
	Trailers TrailerSource
	Journal  Journal
}

// Apply returns d with the journal's marker and the merged trailers added at
// its end. The live trailers come first, each identity once with Generated-by
// over Assisted-by, then the posting agent as Assisted-by when absent.
// Generated-by lines lead. d is not changed.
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

	marker, err := ports.Journal.Receipt(ctx)
	if err != nil {
		return nil, fmt.Errorf("attribute: journal: %w", err)
	}

	if hasPosting {
		live = append(live, Trailer{Key: "Assisted-by", Value: posting.Value})
	}

	ending := []byte("\n")
	if bytes.Contains(text, []byte("\r\n")) {
		ending = []byte("\r\n")
	}

	if marker.Kind != "" && !slices.Contains(doc.Markers(string(text)), marker) {
		text = paragraph(text, ending, "<!-- tbhbdev-"+marker.Kind+":"+marker.ID+" -->")
	}

	if block := merge(live); len(block) > 0 {
		lines := make([]string, len(block))
		for n, line := range block {
			lines[n] = line.Key + ": " + line.Value
		}

		text = paragraph(text, ending, strings.Join(lines, string(ending)))
	}

	return doc.Parse(text, doc.Markdown), nil
}

// merge keeps each value once, Generated-by over Assisted-by, and puts the
// Generated-by lines first. Each value keeps the place of its first line.
func merge(trailers []Trailer) []Trailer {
	merged := make([]Trailer, 0, len(trailers))

	for _, next := range trailers {
		found := slices.IndexFunc(merged, func(m Trailer) bool { return m.Value == next.Value })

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

func rank(line Trailer) int {
	if line.Key == generatedKey {
		return 0
	}

	return 1
}

// paragraph appends line as a paragraph of its own.
func paragraph(text, ending []byte, line string) []byte {
	text = bytes.TrimRight(text, "\r\n")

	return slices.Concat(text, ending, ending, []byte(line), ending)
}
