// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package issue builds the issue create and issue edit commands. Each command reads a whole draft,
// a level-1 title heading and a body, from standard input and sends it through write.Sender, so
// the rules, the lint and the secret scan read the exact text that GitHub receives.
package issue

import (
	"bytes"
	"context"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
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
}

// Run executes args as an issue subcommand: create or edit.
func Run(ctx context.Context, deps Deps, args []string) error {
	group := new(cobra.Command)
	group.Use = "issue"
	group.Short = "Write GitHub issues through the checked path"
	group.SilenceUsage = true
	group.SilenceErrors = true
	group.AddCommand(subcommand(ctx, deps, false), subcommand(ctx, deps, true))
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

func subcommand(ctx context.Context, deps Deps, existing bool) *cobra.Command {
	var (
		repo, snapshot string
		issueNumber    int
		version        int64
		dryRun         bool
	)

	cmd := new(cobra.Command)
	cmd.Use, cmd.Short = "create", "Create an issue from a draft on standard input"

	if existing {
		cmd.Use, cmd.Short = "edit", "Replace the title and body of an issue with a draft on standard input"
	}

	cmd.Args = cobra.NoArgs
	flags := cmd.Flags()
	flags.StringVar(&repo, "repo", "", "repository as owner/name")
	flags.BoolVar(&dryRun, "dry-run", false, "run every check and print the exact body without sending it")

	if existing {
		flags.IntVar(&issueNumber, "number", 0, "issue number")
		flags.Int64Var(&version, "if-version", 0, "refuse unless the issue is at this version")
		flags.StringVar(&snapshot, "if-snapshot", "", "refuse unless the issue still matches this snapshot digest")
	}

	cmd.RunE = func(cmd *cobra.Command, _ []string) error {
		target, err := parseRepo(repo)
		if err != nil {
			return err
		}

		if existing && issueNumber <= 0 {
			return fmt.Errorf("%w: %d", ErrNumber, issueNumber)
		}

		target.Number = issueNumber

		var expect write.Expect

		if cmd.Flags().Changed("if-version") {
			expect.Version = &version
		}

		if snapshot != "" {
			expect.Digest, err = parseDigest(snapshot)
			if err != nil {
				return err
			}
		}

		return send(ctx, deps, target, write.ApplyOptions{Expect: expect, LockHeld: false}, dryRun)
	}

	return cmd
}

func send(ctx context.Context, deps Deps, target ref.Ref, options write.ApplyOptions, dryRun bool) error {
	draft, err := io.ReadAll(deps.Stdin)
	if err != nil {
		return fmt.Errorf("read the draft: %w", err)
	}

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
		_, err = deps.Stdout.Write(withoutTitle(sealed.Body()))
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
