// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package pr builds the pull request commands. Each write sends its text through
// write.Sender, so the rules, the lint and the secret scan read the exact text that GitHub receives.
package pr

import (
	"context"
	"errors"
	"fmt"
	"io"
	"iter"
	"strings"

	"github.com/spf13/cobra"
	"go.tbhb.dev/tbhbdev/factory/content/attribute"
	"go.tbhb.dev/tbhbdev/factory/content/edit"
	"go.tbhb.dev/tbhbdev/factory/content/kind"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/contentports"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/repo"
)

// ErrRepo reports a --repo value that is not owner/name.
var ErrRepo = errors.New("--repo must be owner/name")

// ErrNumber reports a missing or non-positive pull request number.
var ErrNumber = errors.New("the pull request number must be positive")

// ErrTitle reports a missing --title value.
var ErrTitle = errors.New("--title must not be empty")

// ErrBranch reports a missing --head value.
var ErrBranch = errors.New("--head must name the branch to open")

// Deps are the ports the commands use. Writer.Kinds is ignored: each command registers
// the kinds it needs. Open returns the courier that opens a pull request from head into base, and
// OpenedBy is the value of the Opened-by line, which is empty when the opener has no root session.
type Deps struct {
	Writer           write.Writer
	Courier          write.Courier
	Open             func(head, base string) write.Courier
	Audit            write.Audit
	Stdin            io.Reader
	Stdout           io.Writer
	PullRequest      func(context.Context, string, string, int) (contentports.PullView, error)
	OpenPullRequests func(context.Context, string, string, string, string) iter.Seq2[contentports.PullSummary, error]
	OpenedBy         string
}

// Command builds the pull request group without making requests.
func Command(ctx context.Context, deps Deps) *cobra.Command {
	group := new(cobra.Command)
	group.Use = "pr"
	group.Short = "Read and write GitHub pull requests"
	group.SilenceUsage = true
	group.SilenceErrors = true
	group.SetOut(deps.Stdout)
	group.AddCommand(createCommand(ctx, deps), editCommand(ctx, deps), titleCommand(ctx, deps),
		viewCommand(ctx, deps), listCommand(ctx, deps))

	return group
}

// Run executes args as a pr subcommand.
func Run(ctx context.Context, deps Deps, args []string) error {
	group := Command(ctx, deps)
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

// target names pull request number in repo, written as kind.
func target(slug string, number int, name ref.KindName) (ref.Ref, error) {
	owner, repository, err := repo.ParseName(slug)
	if err != nil {
		return ref.Ref{}, fmt.Errorf("%w: %q", ErrRepo, slug)
	}

	if number <= 0 {
		return ref.Ref{}, fmt.Errorf("%w: %d", ErrNumber, number)
	}

	return ref.Ref{
		Kind: name, Repo: ref.Repo{Owner: owner, Name: repository}, ID: "", Commit: "", Path: "", Number: number,
	}, nil
}

// sender returns a sender whose writer knows the pull request kinds and entry.
func (d Deps) sender(dryRun bool, entry ...kind.Kind) (write.Sender, error) {
	registry, err := kind.NewRegistry()
	if err != nil {
		return write.Sender{}, fmt.Errorf("build the kinds: %w", err)
	}

	for _, extra := range entry {
		err = registry.Register(extra)
		if err != nil {
			return write.Sender{}, fmt.Errorf("register the kind: %w", err)
		}
	}

	writer := d.Writer
	writer.Kinds = &registry

	return write.Sender{Writer: writer, Transport: d.Courier, Audit: d.Audit, DryRun: dryRun}, nil
}

// send runs patch through sender and reports the result: the sealed text for a dry run, or the
// pull request that was written.
func (d Deps) send(ctx context.Context, sender write.Sender, pull ref.Ref, patch edit.Patch) error {
	options := write.ApplyOptions{Expect: write.Expect{Version: nil, Digest: [32]byte{}}, LockHeld: false}

	sealed, err := sender.Send(ctx, pull, patch, options)
	if err != nil {
		return fmt.Errorf("send pull request %d: %w", pull.Number, err)
	}

	return d.report(sender, sealed, pull)
}

// report prints the sealed text of a dry run, or the pull request that was written.
func (d Deps) report(sender write.Sender, sealed write.Sealed, pull ref.Ref) error {
	var err error

	if sender.DryRun {
		_, err = d.Stdout.Write(sealed.Body())
	} else {
		_, err = fmt.Fprintf(d.Stdout, "%s/%s#%d\n", pull.Repo.Owner, pull.Repo.Name, pull.Number)
	}

	if err != nil {
		return fmt.Errorf("print the result: %w", err)
	}

	return nil
}

// opener adds the Opened-by line to the live trailers of the pull request being created.
type opener struct {
	attribute.TrailerSource

	value string
}

func (o opener) Live(ctx context.Context) ([]attribute.Trailer, error) {
	live, err := o.TrailerSource.Live(ctx)
	if err != nil {
		return nil, fmt.Errorf("read the live trailers: %w", err)
	}

	return append(live, attribute.Trailer{Key: attribute.OpenedKey, Value: o.value}), nil
}

// numbered remembers the number the courier reports, which Sender does not return.
type numbered struct {
	write.Courier

	number *int
}

func (n numbered) Write(ctx context.Context, sealed write.Sealed, options write.ApplyOptions) (int, error) {
	number, err := n.Courier.Write(ctx, sealed, options)
	*n.number = number

	if err != nil {
		return number, fmt.Errorf("send the pull request: %w", err)
	}

	return number, nil
}

func createCommand(ctx context.Context, deps Deps) *cobra.Command {
	var (
		repo, head, base string
		dryRun           bool
	)

	cmd := new(cobra.Command)
	cmd.Use, cmd.Args = "create", cobra.NoArgs
	cmd.Short = "Open a pull request from a draft on standard input"
	cmd.Flags().StringVar(&repo, "repo", "", "repository as owner/name")
	cmd.Flags().StringVar(&head, "head", "", "the branch to open the pull request from")
	cmd.Flags().StringVar(&base, "base", "main", "the branch to open the pull request into")
	cmd.Flags().BoolVar(&dryRun, "dry-run", false, "run every check and print the exact body without sending it")

	cmd.RunE = func(*cobra.Command, []string) error {
		if head == "" {
			return ErrBranch
		}

		// The number is unknown until GitHub assigns it, so the target carries 1 only to pass the check.
		pull, err := target(repo, 1, ref.Pull)
		if err != nil {
			return err
		}

		pull.Number = 0

		draft, err := io.ReadAll(deps.Stdin)
		if err != nil {
			return fmt.Errorf("read the draft: %w", err)
		}

		text := string(draft)

		sender, err := deps.sender(dryRun)
		if err != nil {
			return err
		}

		if deps.OpenedBy != "" {
			sender.Writer.Attribute.Trailers = opener{
				TrailerSource: sender.Writer.Attribute.Trailers,
				value:         deps.OpenedBy,
			}
		}

		var created int

		sender.Transport = numbered{Courier: deps.Open(head, base), number: &created}
		patch := edit.Patch{Title: nil, Body: &text, Record: nil, Meta: nil, Sections: nil}

		options := write.ApplyOptions{Expect: write.Expect{Version: nil, Digest: [32]byte{}}, LockHeld: false}

		sealed, err := sender.Send(ctx, pull, patch, options)
		if err != nil {
			return fmt.Errorf("open the pull request: %w", err)
		}

		pull.Number = created

		return deps.report(sender, sealed, pull)
	}

	return cmd
}

func editCommand(ctx context.Context, deps Deps) *cobra.Command {
	var (
		repo   string
		number int
		dryRun bool
	)

	cmd := new(cobra.Command)
	cmd.Use, cmd.Args = "edit", cobra.NoArgs
	cmd.Short = "Replace the title and body of a pull request with a draft on standard input"
	addTarget(cmd, &repo, &number, &dryRun)

	cmd.RunE = func(*cobra.Command, []string) error {
		pull, err := target(repo, number, ref.Pull)
		if err != nil {
			return err
		}

		draft, err := io.ReadAll(deps.Stdin)
		if err != nil {
			return fmt.Errorf("read the draft: %w", err)
		}

		text := string(draft)

		sender, err := deps.sender(dryRun)
		if err != nil {
			return err
		}

		patch := edit.Patch{Title: nil, Body: &text, Record: nil, Meta: nil, Sections: nil}

		return deps.send(ctx, sender, pull, patch)
	}

	return cmd
}

func titleCommand(ctx context.Context, deps Deps) *cobra.Command {
	var (
		repo, title string
		number      int
		dryRun      bool
	)

	cmd := new(cobra.Command)
	cmd.Use, cmd.Short, cmd.Args = "title", "Change only the title of a pull request", cobra.NoArgs
	addTarget(cmd, &repo, &number, &dryRun)
	cmd.Flags().StringVar(&title, "title", "", "the new title")

	cmd.RunE = func(*cobra.Command, []string) error {
		pull, err := target(repo, number, ref.PullTitle)
		if err != nil {
			return err
		}

		if strings.TrimSpace(title) == "" {
			return ErrTitle
		}

		only := kind.PR()
		only.Name = string(ref.PullTitle)

		sender, err := deps.sender(dryRun, only)
		if err != nil {
			return err
		}

		patch := edit.Patch{Title: &title, Body: nil, Record: nil, Meta: nil, Sections: nil}

		return deps.send(ctx, sender, pull, patch)
	}

	return cmd
}

func addTarget(cmd *cobra.Command, repo *string, number *int, dryRun *bool) {
	flags := cmd.Flags()
	flags.StringVar(repo, "repo", "", "repository as owner/name")
	flags.IntVar(number, "number", 0, "pull request number")
	flags.BoolVar(dryRun, "dry-run", false, "run every check and print the exact body without sending it")
}
