// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package githubcontent

import (
	"context"
	"errors"
	"fmt"
	"iter"
	"slices"
	"strings"

	"github.com/google/go-github/v93/github"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/contentports"
)

const pullPageSize = 100

// ErrIncompleteFiles reports a listing that did not contain every path counted by GitHub.
var ErrIncompleteFiles = errors.New("githubcontent: incomplete pull request file list")

// PullRequest reads one pull request and iterates its file pages in GitHub's order.
func (c *Client) PullRequest(ctx context.Context, owner, repo string, number int) (contentports.PullView, error) {
	pull, response, err := c.api.PullRequests.Get(ctx, owner, repo, number)
	if err != nil {
		return contentports.PullView{}, classify(response, err)
	}

	var opts github.ListOptions

	opts.PerPage = pullPageSize
	files := make([]string, 0)

	for file, fileErr := range c.api.PullRequests.ListFilesIter(ctx, owner, repo, number, &opts) {
		if fileErr != nil {
			return contentports.PullView{}, classify(nil, fileErr)
		}

		files = append(files, file.GetFilename())
	}

	if len(files) != pull.GetChangedFiles() {
		return contentports.PullView{}, fmt.Errorf(
			"%w: got %d of %d files", ErrIncompleteFiles, len(files), pull.GetChangedFiles(),
		)
	}

	return contentports.PullView{
		PullSummary: new(summarizePull(pull)),
		MergeState:  pull.GetMergeableState(),
		Files:       files,
	}, nil
}

// OpenPullRequests yields matching open pull requests a page at a time until the caller stops.
func (c *Client) OpenPullRequests(
	ctx context.Context, owner, repo, author, label string,
) iter.Seq2[contentports.PullSummary, error] {
	return func(yield func(contentports.PullSummary, error) bool) {
		var opts github.PullRequestListOptions

		opts.State, opts.PerPage = "open", pullPageSize
		for pull, err := range c.api.PullRequests.ListIter(ctx, owner, repo, &opts) {
			if err != nil {
				var empty contentports.PullSummary

				yield(empty, classify(nil, err))

				return
			}

			row := summarizePull(pull)
			byAuthor := author == "" || strings.EqualFold(author, row.Author)
			byLabel := label == "" || slices.ContainsFunc(row.Labels, func(name string) bool {
				return strings.EqualFold(label, name)
			})

			if byAuthor && byLabel && !yield(row, nil) {
				return
			}
		}
	}
}

func summarizePull(pull *github.PullRequest) contentports.PullSummary {
	state := pull.GetState()
	if pull.GetMerged() {
		state = "merged"
	}

	labels := make([]string, 0, len(pull.GetLabels()))
	for _, label := range pull.GetLabels() {
		labels = append(labels, label.GetName())
	}

	return contentports.PullSummary{
		Number: pull.GetNumber(), Title: pull.GetTitle(), State: state, Draft: pull.GetDraft(),
		Author: pull.GetUser().GetLogin(), Labels: labels,
		Head: contentports.PullRef{Ref: pull.GetHead().GetRef(), SHA: pull.GetHead().GetSHA()},
		Base: contentports.PullRef{Ref: pull.GetBase().GetRef(), SHA: pull.GetBase().GetSHA()},
	}
}
