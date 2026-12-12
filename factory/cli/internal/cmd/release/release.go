// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package release builds the release draft command. It sends the release notes through
// write.Sender, so the rules, the lint and the secret scan read the exact text that GitHub
// receives, and it prints the audit line of the send.
package release

import (
	"context"
	"errors"
	"fmt"
	"io"
	"strings"
	"time"

	"github.com/spf13/cobra"
	"go.tbhb.dev/tbhbdev/factory/content/edit"
	"go.tbhb.dev/tbhbdev/factory/content/kind"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/contentports"
)

// ErrRepo reports a --repo value that is not owner/name.
var ErrRepo = errors.New("--repo must be owner/name")

// Deps are the ports the command writes through. The command sets Writer.Kinds itself, because
// the rules of a release name its tag.
type Deps struct {
	Writer  write.Writer
	Courier write.Courier
	Now     func() time.Time
	Stdout  io.Writer
}

// Run executes args as a release subcommand: draft.
func Run(ctx context.Context, deps Deps, args []string) error {
	group := new(cobra.Command)
	group.Use = "release"
	group.Short = "Write GitHub releases through the checked path"
	group.SilenceUsage = true
	group.SilenceErrors = true
	group.AddCommand(draft(ctx, deps))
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

func draft(ctx context.Context, deps Deps) *cobra.Command {
	var repo, notes, commit string

	cmd := new(cobra.Command)
	cmd.Use, cmd.Short = "draft VERSION", "Create a draft release for tag vVERSION"
	cmd.Args = cobra.ExactArgs(1)
	cmd.Flags().StringVar(&repo, "repo", "", "repository as owner/name")
	cmd.Flags().StringVar(&commit, "commit", "", "full commit the release targets")
	cmd.Flags().StringVar(&notes, "notes", "", "release notes that name the version, by default a skeleton line")

	required := cmd.MarkFlagRequired("commit")
	if required != nil {
		panic(required)
	}

	cmd.RunE = func(_ *cobra.Command, args []string) error {
		owner, name, found := strings.Cut(repo, "/")
		if !found || owner == "" || name == "" || strings.Contains(name, "/") {
			return fmt.Errorf("%w: %q", ErrRepo, repo)
		}

		version := args[0]
		tag := "v" + version

		if notes == "" {
			notes = "Skeleton release " + version + "."
		}

		var registry kind.Registry

		err := registry.Register(kind.Release(tag))
		if err != nil {
			return fmt.Errorf("register the release rules: %w", err)
		}

		writer := deps.Writer
		writer.Kinds = &registry

		sender := write.Sender{
			Writer: writer, Transport: deps.Courier, DryRun: false,
			Audit: write.LineSink{Out: deps.Stdout, Now: deps.Now},
		}

		reference := ref.Ref{
			Kind: ref.Release, Repo: ref.Repo{Owner: owner, Name: name}, ID: tag, Commit: commit, Path: "", Number: 0,
		}
		body := "# " + tag + "\n\n" + notes + "\n"
		patch := edit.Patch{Title: nil, Body: &body, Record: nil, Meta: nil, Sections: nil}

		_, err = sender.Send(ctx, reference, patch, write.ApplyOptions{
			Expect: write.Expect{Version: nil, Digest: [32]byte{}}, LockHeld: false, IssueType: "",
		})
		if err != nil {
			return fmt.Errorf("send the release: %w", err)
		}

		return nil
	}

	return cmd
}
