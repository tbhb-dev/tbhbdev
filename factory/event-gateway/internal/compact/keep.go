// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package compact

import (
	"strconv"
	"strings"
)

const (
	maxCommits        = 20
	eventIssueComment = "issue_comment"
	commitsKey        = "commits"
	commitsTotalKey   = "commits_total"
)

// keepList is the tree of paths to retain. A leaf keeps the whole value.
type keepList map[string]keepList

func newKeepList(paths ...string) keepList {
	root := make(keepList)

	for _, path := range append([]string{"action", "sender.login"}, paths...) {
		cursor := root

		for key := range strings.SplitSeq(path, ".") {
			child, ok := cursor[key]
			if !ok {
				child = make(keepList)
				cursor[key] = child
			}

			cursor = child
		}
	}

	return root
}

// pick follows the list through objects and arrays in input order.
func (list keepList) pick(value node) node {
	if len(list) == 0 {
		return value
	}

	switch value.kind {
	case kindObject:
		return value.rewrite(func(entry member) []member {
			child, ok := list[entry.key]
			if !ok {
				return nil
			}

			return []member{{key: entry.key, val: child.pick(entry.val)}}
		})
	case kindArray:
		items := make([]node, len(value.items))
		for i, item := range value.items {
			items[i] = list.pick(item)
		}

		return node{kind: kindArray, text: "", members: nil, items: items}
	case kindString, kindNull, kindLiteral:
		return value
	}

	return value
}

// workflowFields lists the paths of the `workflow_run` and `workflow_job`
// events, under their own key.
func workflowFields(key string) []string {
	fields := []string{
		"id",
		"name",
		"status",
		"conclusion",
		"head_branch",
		"head_sha",
		"event",
		"run_attempt",
		"html_url",
		"pull_requests.number",
	}

	paths := make([]string, len(fields))
	for i, field := range fields {
		paths[i] = key + "." + field
	}

	return paths
}

// githubKeepList matches the value of the X-GitHub-Event header.
func githubKeepList(event string) keepList {
	switch event {
	case eventPush:
		return newKeepList(
			"ref", "before", "after", "created", "deleted", "forced", "base_ref", "compare", "pusher.name",
			"head_commit.id", "head_commit.message", "head_commit.timestamp", "head_commit.author.username",
			commitsKey, commitsTotalKey,
		)
	case "pull_request":
		return newKeepList(
			"number",
			"pull_request.number", "pull_request.title", "pull_request.state", "pull_request.draft",
			"pull_request.merged", "pull_request.merged_at", "pull_request.merge_commit_sha",
			"pull_request.html_url", "pull_request.user.login",
			"pull_request.head.ref", "pull_request.head.sha", "pull_request.base.ref", "pull_request.base.sha",
			"pull_request.labels.name", "pull_request.requested_reviewers.login", "pull_request.body",
			"label.name", "requested_reviewer.login", "changes",
		)
	case "pull_request_review":
		return newKeepList(
			"review.id", "review.state", "review.body", "review.commit_id", "review.html_url",
			"review.submitted_at", "review.user.login",
			"pull_request.number", "pull_request.title", "pull_request.html_url", "pull_request.head.sha",
		)
	case "pull_request_review_comment":
		return newKeepList(
			"comment.id", "comment.body", "comment.path", "comment.line", "comment.commit_id",
			"comment.in_reply_to_id", "comment.html_url", "comment.user.login",
			"pull_request.number", "pull_request.title",
		)
	case eventIssueComment:
		return newKeepList(
			"comment.id", "comment.body", "comment.html_url", "comment.user.login",
			"issue.number", "issue.title", "issue.state", "issue.html_url", "issue.pull_request",
		)
	case "issues":
		return newKeepList(
			"issue.number", "issue.title", "issue.state", "issue.html_url", "issue.body", "issue.user.login",
			"issue.labels.name", "label.name",
		)
	case "check_suite":
		return newKeepList(
			"check_suite.id", "check_suite.status", "check_suite.conclusion", "check_suite.head_branch",
			"check_suite.head_sha", "check_suite.app.slug", "check_suite.pull_requests.number",
		)
	case "check_run":
		return newKeepList(
			"check_run.id", "check_run.name", "check_run.status", "check_run.conclusion", "check_run.head_sha",
			"check_run.html_url", "check_run.app.slug",
			"check_run.check_suite.id", "check_run.check_suite.head_branch", "check_run.pull_requests.number",
		)
	case "workflow_run":
		return newKeepList(append(workflowFields("workflow_run"), "workflow_run.path")...)
	case "workflow_job":
		return newKeepList(workflowFields("workflow_job")...)
	case "create", "delete":
		return newKeepList("ref", "ref_type")
	default:
		return nil
	}
}

// compactPushMember replaces the supplied commit count and limits the commit list.
func compactPushMember(entry member) []member {
	if entry.key == commitsTotalKey {
		return nil
	}

	if entry.key != commitsKey || entry.val.kind != kindArray {
		return []member{entry}
	}

	total := len(entry.val.items)
	shown := entry.val.items[:min(total, maxCommits)]
	items := make([]node, len(shown))

	for i, commit := range shown {
		items[i] = commit.pick("id", "message").rewrite(func(field member) []member {
			if field.key == "message" && field.val.kind == kindString {
				line, _, _ := strings.Cut(field.val.text, "\n")
				field.val = stringNode(strings.TrimSuffix(line, "\r"))
			}

			return []member{field}
		})
	}

	entry.val.items = items

	return []member{entry, {key: commitsTotalKey, val: literal(strconv.Itoa(total))}}
}

// compactIssueCommentMember replaces pull request details with a flag.
func compactIssueCommentMember(entry member) []member {
	if entry.key == "issue" {
		entry.val = entry.val.rewrite(func(field member) []member {
			if field.key == "pull_request" && field.val.kind != kindNull {
				field.val = literal("true")
			}

			return []member{field}
		})
	}

	return []member{entry}
}
