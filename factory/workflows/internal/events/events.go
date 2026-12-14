// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package events names the incoming events that wake workflows.
package events

// Name is the event name in the dispatcher's GitHub envelope.
type Name string

// GitHub event names used by PR workflows.
const (
	PullRequest       Name = "pull_request"
	CheckRun          Name = "check_run"
	PullRequestReview Name = "pull_request_review"
)
