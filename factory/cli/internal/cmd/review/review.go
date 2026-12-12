// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package review builds the checked bodies of a review reply and a review dismissal. Each body
// goes through write.Writer, so the rules, the lint and the secret scan read the exact text that
// a transport sends.
package review

import (
	"context"
	"errors"
	"fmt"
	"regexp"
	"strconv"
	"strings"

	"go.tbhb.dev/tbhbdev/factory/content/edit"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"
)

// Kinds of reference that select the reply and dismissal rules.
const (
	replyKind     ref.KindName = "review-reply"
	dismissalKind ref.KindName = "review-dismissal"
	headLength                 = 8
)

var (
	headPattern = regexp.MustCompile(`^[0-9a-f]{40}$`)

	// ErrNoHead reports a review without a 40-hex commit ID.
	ErrNoHead = errors.New("review lacks a 40-hex commit ID")
	// ErrNoText reports a reply without text.
	ErrNoText = errors.New("reply text is empty")
)

// Target names a submitted review on a pull request.
type Target struct {
	Repo   ref.Repo
	PR     int
	Review int
}

// Reply returns the sealed body of a reply to a review: one line that names the review and the
// first eight characters of its head commit, then the reply marker.
func Reply(ctx context.Context, writer write.Writer, target Target, head, text string) (write.Sealed, error) {
	if !headPattern.MatchString(head) {
		return write.Sealed{}, fmt.Errorf("review %d: %w", target.Review, ErrNoHead)
	}

	if strings.TrimSpace(text) == "" {
		return write.Sealed{}, fmt.Errorf("review %d: %w", target.Review, ErrNoText)
	}

	body := fmt.Sprintf("Re review %d (head %s): %s\n<!-- tbhb-reply v1 review=%d -->",
		target.Review, head[:headLength], text, target.Review)

	return apply(ctx, writer, target, replyKind, body)
}

// Dismiss returns the sealed reason for superseding a review. The transport prefixes it with
// "SUPERSEDED: " when it edits the review.
func Dismiss(ctx context.Context, writer write.Writer, target Target, reason string) (write.Sealed, error) {
	return apply(ctx, writer, target, dismissalKind, reason)
}

func apply(
	ctx context.Context, writer write.Writer, target Target, kind ref.KindName, body string,
) (write.Sealed, error) {
	reference := ref.Ref{
		Kind: kind, Repo: target.Repo, ID: strconv.Itoa(target.Review), Commit: "", Path: "", Number: target.PR,
	}

	var patch edit.Patch

	patch.Body = &body

	options := write.ApplyOptions{
		Expect:    write.Expect{Version: nil, Digest: [32]byte{}},
		LockHeld:  false,
		IssueType: "",
	}

	sealed, err := writer.Apply(ctx, reference, patch, options)
	if err != nil {
		return write.Sealed{}, fmt.Errorf("review %d: %w", target.Review, err)
	}

	return sealed, nil
}
