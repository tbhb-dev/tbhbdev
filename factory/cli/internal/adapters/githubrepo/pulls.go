// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package githubrepo

import (
	"context"
	"iter"
	"slices"

	"github.com/google/go-github/v93/github"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/pr"
)

const defaultPerPage = 100

// PullRequest implements pr.Reader.
func (c *Client) PullRequest(ctx context.Context, owner, name string, number int) (pr.View, error) {
	got, resp, err := c.api.PullRequests.Get(ctx, owner, name, number)
	if err != nil {
		return pr.View{}, classify(resp, err)
	}

	files, err := c.pullRequestFiles(ctx, owner, name, number)
	if err != nil {
		return pr.View{}, err
	}

	return pr.View{
		Number:     got.GetNumber(),
		State:      got.GetState(),
		Head:       got.GetHead().GetRef(),
		Base:       got.GetBase().GetRef(),
		Draft:      got.GetDraft(),
		MergeState: got.GetMergeableState(),
		Files:      files,
	}, nil
}

func (c *Client) pullRequestFiles(ctx context.Context, owner, name string, number int) ([]string, error) {
	files := []string{}
	opts := &github.ListOptions{Page: 1, PerPage: defaultPerPage}

	for {
		page, resp, err := c.api.PullRequests.ListFiles(ctx, owner, name, number, opts)
		if err != nil {
			return nil, classify(resp, err)
		}

		for _, file := range page {
			files = append(files, file.GetFilename())
		}

		if resp == nil || resp.NextPage == 0 {
			return files, nil
		}

		opts.Page = resp.NextPage
	}
}

// ListPullRequests implements pr.Reader with lazy page fetching.
func (c *Client) ListPullRequests(
	ctx context.Context,
	owner, name string,
	filter pr.ListFilter,
) iter.Seq2[pr.Summary, error] {
	return func(yield func(pr.Summary, error) bool) {
		opts := new(github.PullRequestListOptions)
		opts.State = "open"
		opts.Page = 1
		opts.PerPage = defaultPerPage

		for {
			page, resp, err := c.api.PullRequests.List(ctx, owner, name, opts)
			if err != nil {
				var zero pr.Summary
				yield(zero, classify(resp, err))

				return
			}

			if !yieldPage(page, filter, yield) || resp == nil || resp.NextPage == 0 {
				return
			}

			opts.Page = resp.NextPage
		}
	}
}

func yieldPage(page []*github.PullRequest, filter pr.ListFilter, yield func(pr.Summary, error) bool) bool {
	for _, item := range page {
		summary := projectSummary(item)
		if !matchesFilter(summary, filter) {
			continue
		}

		if !yield(summary, nil) {
			return false
		}
	}

	return true
}

func projectSummary(item *github.PullRequest) pr.Summary {
	labels := make([]string, 0, len(item.Labels))
	for _, label := range item.Labels {
		labels = append(labels, label.GetName())
	}

	return pr.Summary{
		Number: item.GetNumber(),
		Title:  item.GetTitle(),
		State:  item.GetState(),
		Author: item.GetUser().GetLogin(),
		Head:   item.GetHead().GetRef(),
		Base:   item.GetBase().GetRef(),
		Draft:  item.GetDraft(),
		Labels: labels,
	}
}

func matchesFilter(summary pr.Summary, filter pr.ListFilter) bool {
	if filter.Author != "" && summary.Author != filter.Author {
		return false
	}

	for _, wanted := range filter.Labels {
		if !slices.Contains(summary.Labels, wanted) {
			return false
		}
	}

	return true
}
