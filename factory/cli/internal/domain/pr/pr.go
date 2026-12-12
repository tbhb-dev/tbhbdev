// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package pr defines pull request read projections and ports.
package pr

import (
	"context"
	"iter"
)

// View is the projection of one pull request that agents may inspect.
type View struct {
	State      string   `json:"state"`
	Head       string   `json:"head"`
	Base       string   `json:"base"`
	MergeState string   `json:"mergeState"`
	Files      []string `json:"files"`
	Number     int      `json:"number"`
	Draft      bool     `json:"draft"`
}

// Summary is one open pull request returned by list.
type Summary struct {
	Title  string   `json:"title"`
	State  string   `json:"state"`
	Author string   `json:"author"`
	Head   string   `json:"head"`
	Base   string   `json:"base"`
	Labels []string `json:"labels"`
	Number int      `json:"number"`
	Draft  bool     `json:"draft"`
}

// ListFilter selects open pull requests by author and labels.
type ListFilter struct {
	Author string
	Labels []string
}

// Reader reads pull requests and lists open pull requests for a repository.
type Reader interface {
	PullRequest(ctx context.Context, owner, name string, number int) (View, error)
	ListPullRequests(ctx context.Context, owner, name string, filter ListFilter) iter.Seq2[Summary, error]
}
