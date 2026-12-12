// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package pr

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"iter"

	"github.com/spf13/cobra"
	"go.tbhb.dev/tbhbdev/factory/content/ref"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/contentports"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/repo"
)

// PullReader reads pull requests and yields open ones without prefetching later pages.
type PullReader interface {
	PullRequest(ctx context.Context, owner, repo string, number int) (contentports.PullView, error)
	OpenPullRequests(ctx context.Context, owner, repo, author, label string) iter.Seq2[contentports.PullSummary, error]
}

func viewCommand(ctx context.Context, deps Deps) *cobra.Command {
	cmd := new(cobra.Command)
	cmd.Use, cmd.Short, cmd.Args = "view", "Show one pull request and its changed files", cobra.NoArgs
	cmd.Annotations = map[string]string{"operation": "pr.view"}
	slug, asJSON := readFlags(cmd)
	number := cmd.Flags().Int("number", 0, "pull request number")

	cmd.RunE = func(*cobra.Command, []string) error {
		pull, err := target(*slug, *number, ref.Pull)
		if err != nil {
			return err
		}

		view, err := deps.Reader.PullRequest(ctx, pull.Repo.Owner, pull.Repo.Name, pull.Number)
		if err != nil {
			return fmt.Errorf("read pull request %d: %w", pull.Number, err)
		}

		if *asJSON {
			return writeJSON(deps.Stdout, view)
		}

		_, err = fmt.Fprintf(
			deps.Stdout,
			"#%d %q\nState: %s\nHead: %q (%s)\nBase: %q (%s)\nDraft: %t\nMerge state: %s\n",
			view.Number, view.Title, view.State, view.Head.Ref, view.Head.SHA, view.Base.Ref, view.Base.SHA,
			view.Draft, view.MergeState,
		)
		if err != nil {
			return fmt.Errorf("print pull request: %w", err)
		}

		for _, file := range view.Files {
			_, err = fmt.Fprintf(deps.Stdout, "  %q\n", file)
			if err != nil {
				return fmt.Errorf("print changed file: %w", err)
			}
		}

		return nil
	}

	return cmd
}

func listCommand(ctx context.Context, deps Deps) *cobra.Command {
	cmd := new(cobra.Command)
	cmd.Use, cmd.Short, cmd.Args = "list", "List open pull requests", cobra.NoArgs
	cmd.Annotations = map[string]string{"operation": "pr.list"}
	slug, asJSON := readFlags(cmd)
	author := cmd.Flags().String("author", "", "filter by GitHub login")
	label := cmd.Flags().String("label", "", "filter by label name")

	cmd.RunE = func(*cobra.Command, []string) error {
		owner, name, err := repo.ParseName(*slug)
		if err != nil {
			return fmt.Errorf("%w: %q", ErrRepo, *slug)
		}

		rows := make([]contentports.PullSummary, 0)

		for pull, readErr := range deps.Reader.OpenPullRequests(ctx, owner, name, *author, *label) {
			if readErr != nil {
				return fmt.Errorf("list open pull requests: %w", readErr)
			}

			if *asJSON {
				rows = append(rows, pull)

				continue
			}

			_, err = fmt.Fprintf(deps.Stdout, "#%d\t%q\t%s\n", pull.Number, pull.Title, pull.Author)
			if err != nil {
				return fmt.Errorf("print pull request: %w", err)
			}
		}

		if *asJSON {
			return writeJSON(deps.Stdout, rows)
		}

		return nil
	}

	return cmd
}

func readFlags(cmd *cobra.Command) (*string, *bool) {
	return cmd.Flags().String("repo", "", "repository as owner/name"),
		cmd.Flags().Bool("json", false, "write JSON")
}

func writeJSON(out io.Writer, value any) error {
	err := json.NewEncoder(out).Encode(value)
	if err != nil {
		return fmt.Errorf("print JSON: %w", err)
	}

	return nil
}
