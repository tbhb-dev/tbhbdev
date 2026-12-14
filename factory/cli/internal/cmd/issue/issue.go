// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package issue builds the issue create, edit, comment and check commands. Each command reads a draft
// from standard input and sends it through write.Sender, so the rules, the lint and the secret scan
// read the exact text that GitHub receives. A create or edit draft is a level-1 title heading and a
// body, and a comment draft is the comment text.
package issue

import (
	"bytes"
	"context"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"strings"

	"github.com/spf13/cobra"
	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/edit"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/contentports"
)

// ErrRepo reports a --repo value that is not owner/name.
var ErrRepo = errors.New("--repo must be owner/name")

// ErrNumber reports a missing or non-positive --number value.
var ErrNumber = errors.New("--number must be a positive issue number")

// ErrSnapshot reports an --if-snapshot value that is not a 64-digit hex digest.
var ErrSnapshot = errors.New("--if-snapshot must be a 64-digit hex digest")

// Deps are the ports the commands write through.
type Deps struct {
	Writer  write.Writer
	Courier write.Courier
	Audit   write.Audit
	Stdin   io.Reader
	Stdout  io.Writer
	// Store holds the issue files the check commands read, one folder per status.
	Store fs.FS
}

// commentKind selects the comment rules, which the transport sends as a comment on the issue.
const commentKind ref.KindName = "issue-comment"

// Run executes args as an issue subcommand: create, edit or comment. Create reads a draft from standard
// input, or with --type writes a Decision or a Request from flags.
func Run(ctx context.Context, deps Deps, args []string) error {
	group := new(cobra.Command)
	group.Use = "issue"
	group.Short = "Write GitHub issues through the checked path"
	group.SilenceUsage = true
	group.SilenceErrors = true
	group.AddCommand(
		subcommand(ctx, deps, nameCreate),
		subcommand(ctx, deps, nameEdit),
		subcommand(ctx, deps, nameComment),
	)
	group.AddCommand(checkCommands(deps)...)
	group.SetArgs(args)

	err := group.ExecuteContext(ctx)
	if err != nil {
		return failure(err)
	}

	return nil
}

// failure gives a refused write the error type whose code the command line maps to an exit class.
func failure(err error) error {
	if _, ok := errors.AsType[*contentports.Error](err); ok {
		return err
	}

	if refused, ok := errors.AsType[*write.Error](err); ok {
		return &contentports.Error{Code: refused.Code, Cause: err}
	}

	return err
}

// number remembers the issue number the courier reports, which the sender does not return.
type number struct {
	write.Courier

	got int
}

func (n *number) Write(ctx context.Context, sealed write.Sealed, options write.ApplyOptions) (int, error) {
	got, err := n.Courier.Write(ctx, sealed, options)
	n.got = got

	if err != nil {
		return got, fmt.Errorf("send the issue: %w", err)
	}

	return got, nil
}

// Subcommand names.
const (
	nameCreate  = "create"
	nameEdit    = "edit"
	nameComment = "comment"
)

// short returns the help line of a subcommand.
func short(name string) string {
	switch name {
	case nameEdit:
		return "Replace the title and body of an issue with a draft on standard input"
	case nameComment:
		return "Add a comment to an issue from standard input"
	default:
		return "Create an issue from a draft on standard input"
	}
}

// values holds what the flags of one subcommand set.
type values struct {
	repo, snapshot string
	typed          typed
	number         int
	version        int64
	dryRun         bool
}

func subcommand(ctx context.Context, deps Deps, name string) *cobra.Command {
	var got values

	existing := name != nameCreate

	cmd := new(cobra.Command)
	cmd.Use, cmd.Short = name, short(name)

	cmd.Args = cobra.NoArgs
	flags := cmd.Flags()
	flags.StringVar(&got.repo, "repo", "", "repository as owner/name")
	flags.BoolVar(&got.dryRun, "dry-run", false, "run every check and print the exact body without sending it")

	if !existing {
		flags.StringVar(&got.typed.kind, "type", "", "write a Decision or a Request from flags instead of a draft")
		flags.StringVar(&got.typed.title, "title", "", "title of a typed issue")
		flags.StringVar(&got.typed.question, "question", "", "question of a Request")
		flags.StringVar(
			&got.typed.outcome,
			"outcome",
			"",
			"the choice a Decision has to make, in one sentence (default: the title)",
		)
		flags.StringVar(
			&got.typed.verification,
			"verification",
			"",
			"how to show a Decision was made and recorded (default: a standard check)",
		)
		flags.StringArrayVar(&got.typed.options, "option", nil, "option of a Decision, two to five times")
		flags.StringVar(&got.typed.recommend, "recommend", "", "the recommended option of a Decision")
		flags.StringVar(&got.typed.reason, "reason", "", "why the recommended option is best")
		flags.StringVar(&got.typed.undo, "undo", "", "how to undo the Decision")
		flags.StringArrayVar(&got.typed.checked, "checked", nil, "earlier Decision the author checked, as owner/name#N")
	}

	if existing {
		flags.IntVar(&got.number, "number", 0, "issue number")
	}

	if existing && name != nameComment {
		flags.Int64Var(&got.version, "if-version", 0, "refuse unless the issue is at this version")
		flags.StringVar(&got.snapshot, "if-snapshot", "", "refuse unless the issue still matches this snapshot digest")
	}

	cmd.RunE = func(cmd *cobra.Command, _ []string) error {
		return got.run(ctx, deps, cmd, name)
	}

	return cmd
}

func (v *values) run(ctx context.Context, deps Deps, cmd *cobra.Command, name string) error {
	target, err := parseRepo(v.repo)
	if err != nil {
		return err
	}

	if name != nameCreate && v.number <= 0 {
		return fmt.Errorf("%w: %d", ErrNumber, v.number)
	}

	target.Number = v.number

	if name == nameComment {
		target.Kind = commentKind
	}

	var expect write.Expect

	if cmd.Flags().Changed("if-version") {
		expect.Version = &v.version
	}

	if v.snapshot != "" {
		expect.Digest, err = parseDigest(v.snapshot)
		if err != nil {
			return err
		}
	}

	draft, err := v.draft(deps, name)
	if err != nil {
		return err
	}

	issueType := ""
	if name == nameCreate {
		issueType = v.typed.kind
	}

	return send(
		ctx,
		deps,
		target,
		draft,
		write.ApplyOptions{Expect: expect, LockHeld: false, IssueType: issueType},
		v.dryRun,
	)
}

// draft returns the text to send: the typed issue the flags describe, or the draft on standard input.
func (v *values) draft(deps Deps, name string) ([]byte, error) {
	if name == nameCreate && v.typed.kind != "" {
		return v.typed.draft()
	}

	draft, err := io.ReadAll(deps.Stdin)
	if err != nil {
		return nil, fmt.Errorf("read the draft: %w", err)
	}

	return draft, nil
}

func send(ctx context.Context, deps Deps, target ref.Ref, draft []byte, options write.ApplyOptions, dryRun bool) error {
	text := string(draft)

	var patch edit.Patch

	patch.Body = &text

	courier := &number{Courier: deps.Courier, got: 0}
	sender := write.Sender{Writer: deps.Writer, Transport: courier, Audit: deps.Audit, DryRun: dryRun}

	sealed, err := sender.Send(ctx, target, patch, options)
	if err != nil {
		return fmt.Errorf("send the issue: %w", err)
	}

	if dryRun {
		_, err = deps.Stdout.Write(printed(target, sealed.Body()))
	} else {
		_, err = fmt.Fprintf(
			deps.Stdout,
			"%s/%s#%d\n",
			target.Repo.Owner,
			target.Repo.Name,
			max(courier.got, target.Number),
		)
	}

	if err != nil {
		return fmt.Errorf("print the result: %w", err)
	}

	return nil
}

// printed returns what a dry run shows: a comment as it is sent, and any other draft without its title.
func printed(target ref.Ref, body []byte) []byte {
	if target.Kind == commentKind {
		return body
	}

	return withoutTitle(body)
}

// withoutTitle returns the body GitHub receives: the sealed text without the first level-1 heading,
// which the courier sends as the issue title. It mirrors the courier so a dry run shows what is sent.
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

func parseRepo(value string) (ref.Ref, error) {
	owner, name, found := strings.Cut(value, "/")
	if !found || owner == "" || name == "" || strings.Contains(name, "/") {
		return ref.Ref{}, fmt.Errorf("%w: %q", ErrRepo, value)
	}

	return ref.Ref{
		Kind:   ref.Issue,
		Repo:   ref.Repo{Owner: owner, Name: name},
		ID:     "",
		Commit: "",
		Path:   "",
		Number: 0,
	}, nil
}

func parseDigest(value string) ([32]byte, error) {
	var digest [32]byte

	raw, err := hex.DecodeString(value)
	if err != nil || len(raw) != len(digest) {
		return digest, fmt.Errorf("%w: %q", ErrSnapshot, value)
	}

	return [32]byte(raw), nil
}
