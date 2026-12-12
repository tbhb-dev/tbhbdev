// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package githubcontent writes GitHub issues, comments and pull requests through go-github from a
// fixed origin. It sets up its client the way githubrepo does: a pinned certificate pool, one
// origin, and a quota slot and a token for each request.
package githubcontent

import (
	"bytes"
	"context"
	"crypto/sha256"
	"crypto/x509"
	"errors"
	"fmt"
	"net/http"
	"slices"
	"strings"
	"time"

	"github.com/google/go-github/v93/github"
	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/write"

	contentref "go.tbhb.dev/tbhbdev/factory/content/ref"
	githubsupport "go.tbhb.dev/tbhbdev/factory/support/github"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/contentports"
)

const requestTimeout = 30 * time.Second

// ErrUnpinned reports a missing certificate pool.
var ErrUnpinned = errors.New("githubcontent: an https origin and a certificate pool are required")

// ErrRefused is the cause of an auth refusal: GitHub did not accept the credentials.
var ErrRefused = errors.New("githubcontent: credentials refused")

// ErrMoved is the cause of a stale refusal: the target is no longer the one the caller read.
var ErrMoved = errors.New("githubcontent: the live issue is not the one the caller read")

// ErrUnknownOp reports a payload whose Op this client does not send.
var ErrUnknownOp = errors.New("githubcontent: unknown write")

// Client reads and writes content on one origin.
type Client struct {
	api *github.Client
}

// New builds a client that sends every request to origin, trusts only pool, and requires reserve
// and token for each request. It sends each request once.
func New(
	origin string,
	pool *x509.CertPool,
	reserve func(context.Context) error,
	token func(context.Context) (string, error),
) (*Client, error) {
	if pool == nil {
		return nil, ErrUnpinned
	}

	var cfg githubsupport.Config

	cfg.Origin = origin
	cfg.Roots = pool
	cfg.Reserve = reserve
	cfg.Token = token
	cfg.Timeout = requestTimeout
	cfg.MaxRetries = 0

	api, err := githubsupport.New(cfg)
	if err != nil {
		return nil, fmt.Errorf("create content client: %w", err)
	}

	return &Client{api: api}, nil
}

// liveIssue is the part of an issue the precondition reads. Version is not a go-github field.
type liveIssue struct {
	Title   string `json:"title"`
	Body    string `json:"body"`
	State   string `json:"state"`
	Labels  []struct{ Name string }
	Version int64 `json:"version"`
}

func (i liveIssue) snapshot() [32]byte {
	names := make([]string, 0, len(i.Labels))
	for _, label := range i.Labels {
		names = append(names, label.Name)
	}

	slices.Sort(names)

	return sha256.Sum256([]byte(strings.Join([]string{i.Title, i.Body, i.State, strings.Join(names, ",")}, "\x00")))
}

// Target implements contentports.Transport. A missing issue is a Target that does not exist.
func (c *Client) Target(ctx context.Context, ref contentports.Ref) (contentports.Target, error) {
	repository, resp, err := c.api.Repositories.Get(ctx, ref.Owner, ref.Repo)
	if err != nil {
		return contentports.Target{}, classify(resp, err)
	}

	var found contentports.Target

	found.Private = repository.GetPrivate()

	if ref.Number == 0 {
		return found, nil
	}

	live, resp, err := c.read(ctx, ref)
	if resp != nil && resp.StatusCode == http.StatusNotFound {
		return found, nil
	} else if err != nil {
		return contentports.Target{}, err
	}

	found.Exists, found.Version, found.Snapshot = true, live.Version, live.snapshot()

	return found, nil
}

// Courier sends sealed issues through a Client. It implements write.Courier, which the client
// cannot do itself because its own Write takes a Payload.
type Courier struct {
	Client *Client
	// Head and Base name the branches of a new pull request. Other writes ignore them.
	Head, Base string
}

// Write sends a sealed issue, a pull request edit or title change, or a draft release when the
// sealed reference is a release. The title is the first level-1 heading of the sealed body, and
// the rest of the body is the text. It returns the number of the created or updated issue or pull
// request, or zero for a release.
func (c Courier) Write(ctx context.Context, sealed write.Sealed, options write.ApplyOptions) (int, error) {
	result, err := c.Client.Write(ctx, payloadOf(sealed, c.Head, c.Base, options.IssueType))
	if err != nil {
		return 0, err
	}

	return result.Number, nil
}

// withoutTitle removes the first level-1 heading line, the one Sealed.Title reads, from body and
// leaves the front matter and everything else as written.
func withoutTitle(body []byte) []byte {
	parsed := doc.Parse(body, doc.Markdown)

	for index, section := range parsed.Sections() {
		if section.Level() != 1 {
			continue
		}

		_, rest, _ := bytes.Cut(section.Raw(), []byte("\n"))

		err := parsed.Patch(index, bytes.TrimLeft(rest, "\r\n"))
		if err != nil {
			return body
		}

		return parsed.Render()
	}

	return body
}

// commentKind is the kind of reference whose sealed body is posted as a comment.
const commentKind = "issue-comment"

func payloadOf(sealed write.Sealed, head, base, issueType string) contentports.Payload {
	reference := sealed.Ref()

	if reference.Kind == commentKind {
		return contentports.Payload{
			Title:     "",
			Body:      string(sealed.Body()),
			Head:      "",
			Base:      "",
			Tag:       "",
			Commit:    "",
			IssueType: "",
			Ref: contentports.Ref{
				Owner:  reference.Repo.Owner,
				Repo:   reference.Repo.Name,
				Number: reference.Number,
			},
			Seen: sealed.Seen(),
			Op:   contentports.OpComment,
		}
	}

	body := withoutTitle(sealed.Body())

	operation, tag, commit := contentports.OpIssue, "", ""

	switch reference.Kind {
	case contentref.Pull:
		operation = contentports.OpPREdit

		if sealed.Op() == write.Create {
			operation = contentports.OpPRCreate
		}
	case contentref.PullTitle:
		operation = contentports.OpPRTitle
	case contentref.Release:
		operation, tag, commit = contentports.OpRelease, reference.ID, reference.Commit
	case contentref.Repository, contentref.Issue, contentref.Run, contentref.Commit, contentref.File:
	}

	return contentports.Payload{
		Title:     sealed.Title(),
		Body:      string(body),
		Head:      head,
		Base:      base,
		Tag:       tag,
		Commit:    commit,
		IssueType: issueType,
		Ref:       contentports.Ref{Owner: reference.Repo.Owner, Repo: reference.Repo.Name, Number: reference.Number},
		Seen:      sealed.Seen(),
		Op:        operation,
	}
}

// Write implements contentports.Transport. A write on a numbered target reads it again first and
// refuses when it no longer matches payload.Seen.
func (c *Client) Write(ctx context.Context, payload contentports.Payload) (contentports.Result, error) {
	ref := payload.Ref

	if ref.Number != 0 {
		live, _, err := c.read(ctx, ref)
		if err != nil {
			return contentports.Result{}, err
		}

		if live.snapshot() != payload.Seen {
			return contentports.Result{}, &contentports.Error{Code: contentports.CodeStale, Cause: ErrMoved}
		}
	}

	number, resp, err := c.send(ctx, payload)
	if err != nil {
		return contentports.Result{}, classify(resp, err)
	}

	return contentports.Result{Number: number}, nil
}

// send performs the write payload.Op names and returns the number it reached.
func (c *Client) send(ctx context.Context, payload contentports.Payload) (int, *github.Response, error) {
	ref := payload.Ref

	switch payload.Op {
	case contentports.OpComment:
		return c.comment(ctx, payload)
	case contentports.OpPRCreate:
		var request github.CreatePullRequest

		request.Title, request.Body, request.Head, request.Base = &payload.Title, &payload.Body, payload.Head, payload.Base
		pull, resp, err := c.api.PullRequests.Create(ctx, ref.Owner, ref.Repo, request)

		return pull.GetNumber(), resp, err
	case contentports.OpPREdit, contentports.OpPRTitle, contentports.OpPRClose:
		return c.editPull(ctx, payload)
	case contentports.OpIssue:
		return c.writeIssue(ctx, payload)
	case contentports.OpRelease:
		return c.release(ctx, payload)
	}

	return 0, nil, fmt.Errorf("%w: %d", ErrUnknownOp, payload.Op)
}

func (c *Client) comment(ctx context.Context, payload contentports.Payload) (int, *github.Response, error) {
	ref := payload.Ref

	var request github.IssueCommentRequest

	request.Body = payload.Body

	_, resp, err := c.api.Issues.CreateComment(ctx, ref.Owner, ref.Repo, ref.Number, request)
	if err != nil {
		return 0, resp, fmt.Errorf("create comment: %w", err)
	}

	return ref.Number, resp, nil
}

// release creates a draft release on payload.Commit. A release has no number, so it returns zero.
func (c *Client) release(ctx context.Context, payload contentports.Payload) (int, *github.Response, error) {
	var request github.CreateReleaseRequest

	request.TagName, request.TargetCommitish = payload.Tag, &payload.Commit
	request.Name, request.Body, request.Draft = &payload.Title, &payload.Body, new(true)

	_, resp, err := c.api.Repositories.CreateRelease(ctx, payload.Ref.Owner, payload.Ref.Repo, request)
	if err != nil {
		return 0, resp, fmt.Errorf("create release: %w", err)
	}

	return 0, resp, nil
}

func (c *Client) writeIssue(ctx context.Context, payload contentports.Payload) (int, *github.Response, error) {
	ref := payload.Ref

	if ref.Number == 0 {
		var request github.CreateIssueRequest

		request.Title, request.Body = payload.Title, &payload.Body
		if payload.IssueType != "" {
			request.Type = &payload.IssueType
		}

		issue, resp, err := c.api.Issues.Create(ctx, ref.Owner, ref.Repo, request)

		return issue.GetNumber(), resp, err
	}

	var request github.UpdateIssueRequest

	request.Title, request.Body = &payload.Title, &payload.Body
	issue, resp, err := c.api.Issues.Update(ctx, ref.Owner, ref.Repo, ref.Number, request)

	return issue.GetNumber(), resp, err
}

func (c *Client) editPull(ctx context.Context, payload contentports.Payload) (int, *github.Response, error) {
	var edit github.PullRequest

	if payload.Op == contentports.OpPRClose {
		edit.State = new("closed")
	} else {
		edit.Title = &payload.Title
		if payload.Op == contentports.OpPREdit {
			edit.Body = &payload.Body
		}
	}

	ref := payload.Ref
	pull, resp, err := c.api.PullRequests.Edit(ctx, ref.Owner, ref.Repo, ref.Number, &edit)

	return pull.GetNumber(), resp, err
}

func (c *Client) read(ctx context.Context, ref contentports.Ref) (liveIssue, *github.Response, error) {
	path := fmt.Sprintf("repos/%s/%s/issues/%d", ref.Owner, ref.Repo, ref.Number)

	req, err := c.api.NewRequest(ctx, http.MethodGet, path, nil)
	if err != nil {
		return liveIssue{}, nil, &contentports.Error{Code: contentports.CodeTool, Cause: err}
	}

	var live liveIssue

	resp, err := c.api.Do(req, &live)
	if err != nil {
		return liveIssue{}, resp, classify(resp, err)
	}

	return live, resp, nil
}

// classify turns a failed response into the content error that carries its code.
func classify(resp *github.Response, err error) error {
	if resp != nil && resp.Response != nil &&
		(resp.StatusCode == http.StatusUnauthorized || resp.StatusCode == http.StatusForbidden) {
		return &contentports.Error{
			Code:  contentports.CodeAuth,
			Cause: fmt.Errorf("%w: status %d", ErrRefused, resp.StatusCode),
		}
	}

	return &contentports.Error{Code: contentports.CodeTool, Cause: err}
}
