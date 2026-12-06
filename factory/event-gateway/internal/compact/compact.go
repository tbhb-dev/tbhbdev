// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package compact

import (
	"bytes"
	"encoding/json"
	"errors"
	"strconv"
	"strings"
	"unicode/utf8"
)

const (
	// maxString is the longest string kept whole.
	maxString = 2048
	// maxNodes is the most JSON values in a payload. About 60,000 make a push
	// of 2048 commits, and a tree of 200,000 takes tens of megabytes.
	maxNodes = 200_000

	githubProvider = "github"
	eventPush      = "push"
)

// ErrInvalidPayload means the payload isn't valid JSON.
var ErrInvalidPayload = errors.New("payload is not valid JSON")

// ErrTooComplex means the payload has more than `maxNodes` JSON values.
var ErrTooComplex = errors.New("payload has too many JSON values")

// isUserKey reports whether an object under `key` is a user.
func isUserKey(key string) bool {
	switch key {
	case "sender", "user", "pusher", "owner", "author", "committer", "requested_reviewers":
		return true
	}

	return false
}

// isGitIdentity reports whether `path` in a GitHub push holds a Git identity,
// a name and an email. An array adds nothing to a path.
func isGitIdentity(path string) bool {
	switch path {
	case "pusher", "head_commit.author", "head_commit.committer", "commits.author", "commits.committer":
		return true
	}

	return false
}

// reduction lists the fields that an object under `key` is reduced to, or nil.
// The user keys are absent, since `isUserKey` and the fields login and type
// cover them.
func reduction(key string) []string {
	switch key {
	case "repository":
		return []string{"full_name", "default_branch", "private"}
	case "organization", "installation", "enterprise":
		return []string{"id"}
	}

	return nil
}

// Payload reduces a webhook payload to a selection of its fields,
// enough for a session to notice that something happened. Some third-party
// text, such as bodies and commit messages, stays. The agent fetches the rest
// from the provider's API or command-line tool.
//
// Payload is pure and deterministic. The output keeps the key order of the
// input and has no whitespace.
//
// # Generic rules
//
// Every event gets these, whatever the provider:
//
//   - Drop the API link keys. These are the keys that end in `_url`, apart
//     from `html_url`, and the bare key spelled as the lower case of URL. The
//     key `compare` stays, and no rule drops it.
//   - Drop `node_id`, `gravatar_id`, `_links`, `performed_via_github_app`,
//     `reactions` and `author_association`.
//   - Reduce a user object to the `login` and `type` that it has, with or
//     without a `login`. The keys
//     `sender`, `user`, `pusher`, `owner`, `author` and `committer` hold user
//     objects, and so do the items of `requested_reviewers`. The exception is
//     a Git identity in a GitHub `push`: `pusher`, `head_commit.author`,
//     `head_commit.committer`, and `author` and `committer` of each of
//     `commits`. These skip the reduction and the push keep list selects
//     the fields that stay.
//   - Reduce `repository` to `full_name`, `default_branch` and `private`.
//     Reduce `organization`, `installation` and `enterprise` to `id`.
//   - Cut a string over 2 KiB to its first 2 KiB, ending on a character
//     boundary. Append `…[N bytes cut]`, where N counts the bytes removed.
//
// A reduction keeps the listed members that the object has and adds none.
//
// # Keep-lists
//
// A GitHub event listed in keep.go keeps its listed paths after the generic
// rules, together with `action` and `sender.login`. Missing paths are skipped.
// A path through an array applies to each item. Other events get the generic
// rules only.
//
// A GitHub push keeps at most 20 commits, each with its ID and the first
// line of its message. The original array length goes in `commits_total`
// immediately after `commits` and replaces any count from the payload.
// A GitHub `issue_comment` turns a non-null `issue.pull_request` into true.
//
// # Limit
//
// A payload with more than 200,000 JSON values gets ErrTooComplex. The parsed
// values take far more memory than their text.
//
// Payload returns the compact form of payload, the JSON body of the event of
// the given provider and name. It returns ErrInvalidPayload when payload isn't
// valid JSON, and ErrTooComplex when it has more than `maxNodes` values. The
// caller should deliver the whole payload for either error.
func Payload(provider, event string, payload json.RawMessage) (json.RawMessage, error) {
	if !json.Valid(payload) {
		return nil, ErrInvalidPayload
	}

	dec := json.NewDecoder(bytes.NewReader(payload))
	dec.UseNumber()

	read := &parser{dec: dec, limit: len(payload), budget: maxNodes, nodes: 0, over: false}

	tree := read.parse()
	if read.over {
		return nil, ErrTooComplex
	}

	push := provider == githubProvider && event == eventPush
	root := simplify(tree, "", "", push)

	if provider == githubProvider {
		switch event {
		case eventPush:
			root = root.rewrite(compactPushMember)
		case eventIssueComment:
			root = root.rewrite(compactIssueCommentMember)
		}

		root = githubKeepList(event).pick(root)
	}

	return render(root), nil
}

// simplify applies the generic rules to `value`, the value of the member `key`
// at `path`, the keys from the root joined by dots. The items of an array take
// the key and the path of the array. In a `push` the Git identities skip the
// user reduction.
func simplify(value node, key, path string, push bool) node {
	switch value.kind {
	case kindObject:
		return simplifyObject(value, key, path, push)
	case kindArray:
		items := make([]node, len(value.items))
		for i, item := range value.items {
			items[i] = simplify(item, key, path, push)
		}

		return node{kind: kindArray, text: "", members: nil, items: items}
	case kindString:
		return stringNode(cut(value.text))
	case kindNull, kindLiteral:
		return value
	}

	return value
}

func simplifyObject(value node, key, path string, push bool) node {
	switch {
	case isUserKey(key) && (!push || !isGitIdentity(path)):
		value = value.pick("login", "type")
	case reduction(key) != nil:
		value = value.pick(reduction(key)...)
	}

	return value.rewrite(func(entry member) []member {
		if dropped(entry.key) {
			return nil
		}

		return []member{{key: entry.key, val: simplify(entry.val, entry.key, join(path, entry.key), push)}}
	})
}

// join appends `key` to `path`.
func join(path, key string) string {
	if path == "" {
		return key
	}

	return path + "." + key
}

// dropped reports whether the generic rules leave out a member named `key`: the
// listed keys and the link keys.
func dropped(key string) bool {
	switch key {
	case "node_id", "gravatar_id", "_links", "performed_via_github_app", "reactions", "author_association":
		return true
	}

	return key == "url" || (strings.HasSuffix(key, "_url") && key != "html_url")
}

// cut shortens `text` to `maxString` bytes at most, ending on a character
// boundary. The suffix tells how many bytes it removed.
func cut(text string) string {
	if len(text) <= maxString {
		return text
	}

	// A character takes four bytes at most, so the start of the character that
	// spans the limit is no more than three bytes back. The loop runs the
	// length of the longest character.
	end := maxString

	for range utf8.UTFMax {
		if !utf8.RuneStart(text[end]) {
			end--
		}
	}

	return text[:end] + "…[" + strconv.Itoa(len(text)-end) + " bytes cut]"
}
