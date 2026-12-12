// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package merge builds the checked message of a squash merge. The message goes through
// write.Writer, so the rules, the lint and the secret scan read the exact text that a transport
// sends, and the lint reads the text before the trailer block.
package merge

import (
	"context"
	"fmt"
	"regexp"
	"strings"

	"go.tbhb.dev/tbhbdev/factory/content/attribute"
	"go.tbhb.dev/tbhbdev/factory/content/edit"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"
)

// mergeKind selects the rules and the lint of a merge message.
const mergeKind ref.KindName = "merge-commit"

var (
	trailerLine = regexp.MustCompile(`^(Generated-by|Assisted-by):[ \t]*(\S.*)$`)
	openedLine  = regexp.MustCompile(`^Opened-by: `)
)

// Pull is the pull request a merge message is built from.
type Pull struct {
	Repo  ref.Repo
	Title string
	// Body is the text of the message body, with the pull request's attribution trailers as its
	// final paragraph.
	Body   string
	Number int
}

// Message returns the sealed message for merging pull: the title and number as the subject, the
// body, and the pull request's own trailers as the final block. The Opened-by line stays out.
func Message(ctx context.Context, writer write.Writer, pull Pull) (write.Sealed, error) {
	prose, trailers := split(pull.Body)
	text := fmt.Sprintf("%s (#%d)\n\n%s\n", pull.Title, pull.Number, prose)

	var patch edit.Patch

	patch.Body = &text
	writer.Attribute = attribute.Ports{Identity: anonymous{}, Trailers: copied(trailers)}

	reference := ref.Ref{
		Kind: mergeKind, Repo: pull.Repo, ID: "", Commit: "", Path: "", Number: pull.Number,
	}
	options := write.ApplyOptions{
		Expect:    write.Expect{Version: nil, Digest: [32]byte{}},
		LockHeld:  false,
		IssueType: "",
	}

	sealed, err := writer.Apply(ctx, reference, patch, options)
	if err != nil {
		return write.Sealed{}, fmt.Errorf("merge message for pull request %d: %w", pull.Number, err)
	}

	return sealed, nil
}

// split separates the final paragraph of attribution trailers from body, and drops its Opened-by
// lines. A trailer anywhere else stays in the prose, where the attribute stage refuses it.
func split(body string) (string, []attribute.Trailer) {
	lines := strings.Split(strings.TrimRight(body, " \t\r\n"), "\n")
	start := len(lines)

	for start > 0 && (trailerLine.MatchString(lines[start-1]) || openedLine.MatchString(lines[start-1])) {
		start--
	}

	if start > 0 && strings.TrimSpace(lines[start-1]) != "" {
		start = len(lines)
	}

	var trailers []attribute.Trailer

	for _, line := range lines[start:] {
		if found := trailerLine.FindStringSubmatch(line); found != nil {
			trailers = append(trailers, attribute.Trailer{Key: found[1], Value: found[2]})
		}
	}

	return strings.TrimRight(strings.Join(lines[:start], "\n"), " \t\r\n"), trailers
}

// copied gives the attribute stage the trailers of the pull request.
type copied []attribute.Trailer

func (c copied) Live(context.Context) ([]attribute.Trailer, error) { return c, nil }

// anonymous adds no posting agent: the merge copies the pull request's trailers and no others.
type anonymous struct{}

func (anonymous) Posting(context.Context) (attribute.Trailer, bool, error) {
	return attribute.Trailer{Key: "", Value: ""}, false, nil
}
