// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package testkit_test

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
	"testing/synctest"

	"github.com/spf13/cobra"

	"go.tbhb.dev/tbhbdev/factory/support/testkit"
)

const (
	operationTag = "operation"
	viewName     = "view"
)

func command(use, short string) *cobra.Command {
	var cmd cobra.Command

	cmd.Use = use
	cmd.Short = short

	return &cmd
}

func TestCheckTree(t *testing.T) {
	t.Parallel()

	for _, test := range []struct {
		name   string
		change func(root, group, leaf *cobra.Command)
		want   string
	}{
		{
			name: "excess depth",
			change: func(_, group, _ *cobra.Command) {
				item := command("item", "")
				settings := command("settings", "")
				settings.AddCommand(command(viewName, ""))
				item.AddCommand(settings)
				group.AddCommand(item)
			},
			want: "fixture repo item settings view: excess command depth: 4 exceeds 3",
		},
		{
			name: "duplicate operation on hidden command",
			change: func(_, group, leaf *cobra.Command) {
				show := command("show", "")
				show.Hidden = true
				show.Annotations = leaf.Annotations
				group.AddCommand(show)
			},
			want: `fixture repo view: duplicate operation "repo.view" also used by fixture repo show`,
		},
		{
			name: "inherited long name conflict",
			change: func(root, _, leaf *cobra.Command) {
				root.PersistentFlags().Bool("json", false, "Write JSON")
				leaf.Flags().Bool("json", false, "Write a different JSON result")
			},
			want: "fixture repo view: conflicting flag --json",
		},
		{
			name: "inherited shorthand conflict",
			change: func(root, _, leaf *cobra.Command) {
				root.PersistentFlags().BoolP("plain", "p", false, "Write plain text")
				leaf.Flags().BoolP("preview", "p", false, "Preview the result")
			},
			want: "fixture repo view: conflicting flag -p",
		},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			root := command("fixture", "")
			group := command("repo", "")
			leaf := command(viewName, "")
			leaf.Annotations = map[string]string{operationTag: "repo.view"}

			root.AddCommand(group)
			group.AddCommand(leaf)
			test.change(root, group, leaf)

			err := testkit.CheckTree(root)
			if err == nil || !strings.Contains(err.Error(), test.want) {
				t.Errorf("CheckTree() = %v, want %q", err, test.want)
			}
		})
	}
}

type fixtureState struct {
	writes []string
	calls  int
}

func (state *fixtureState) root() *cobra.Command {
	root := command("fixture", "Exercise command UX")
	root.SilenceUsage = true
	root.PersistentPreRun = func(*cobra.Command, []string) {
		state.calls++
	}
	root.CompletionOptions.DisableDefaultCmd = true
	root.PersistentFlags().BoolP("plain", "p", false, "Write plain text")

	group := command("repo", "Manage repositories")
	item := command("item", "Manage repository items")

	var jsonOutput, dryRun bool

	view := command(viewName, "View an item")
	view.Args = cobra.NoArgs
	view.Aliases = []string{"show"}
	view.Annotations = map[string]string{operationTag: "item.view"}
	view.RunE = func(cmd *cobra.Command, _ []string) error {
		if jsonOutput {
			return json.NewEncoder(cmd.OutOrStdout()).Encode(map[string]string{"name": "example"})
		}

		return writeFixture(cmd.OutOrStdout(), "example")
	}
	view.Flags().BoolVarP(&jsonOutput, "json", "j", false, "Write JSON")

	apply := command("apply NAME", "Apply an item")
	apply.Args = cobra.ExactArgs(1)
	apply.Annotations = map[string]string{operationTag: "item.apply"}
	apply.RunE = func(cmd *cobra.Command, args []string) error {
		if dryRun {
			return writeFixture(cmd.ErrOrStderr(), "would apply "+args[0])
		}

		state.writes = append(state.writes, args[0])

		return writeFixture(cmd.OutOrStdout(), "applied "+args[0])
	}
	apply.Flags().BoolVarP(&dryRun, "dry-run", "j", false, "Preview the write")
	item.AddCommand(view, apply)
	group.AddCommand(item)
	root.AddCommand(group)

	return root
}

func writeFixture(w io.Writer, message string) error {
	_, err := fmt.Fprintln(w, message)
	if err != nil {
		return fmt.Errorf("write fixture output: %w", err)
	}

	return nil
}

func (state *fixtureState) execute(ctx context.Context, stdin io.Reader, args ...string) (string, string, error) {
	root := state.root()

	checkErr := testkit.CheckTree(root)
	if checkErr != nil {
		return "", "", fmt.Errorf("invalid fixture tree: %w", checkErr)
	}

	var stdout, stderr bytes.Buffer

	root.SetArgs(args)
	root.SetIn(stdin)
	root.SetOut(&stdout)
	root.SetErr(&stderr)

	err := root.ExecuteContext(ctx)

	return stdout.String(), stderr.String(), errors.Join(err, testkit.CheckTree(root))
}

func TestCompareGolden(t *testing.T) {
	t.Parallel()

	path := filepath.Join(t.TempDir(), "output.golden")
	want := []byte("first \r\nsecond\x00")

	err := os.WriteFile(path, want, 0o600)
	if err != nil {
		t.Fatal(err)
	}

	err = testkit.CompareGolden(path, want)
	if err != nil {
		t.Errorf("matching bytes: %v", err)
	}

	err = testkit.CompareGolden(path, []byte("first \r\nsecond\n"))
	if err == nil || !strings.Contains(err.Error(), path) {
		t.Errorf("one-byte mismatch: got %v, want an error naming %q", err, path)
	}

	got, err := os.ReadFile(path) // #nosec G304 -- The fixture was created under this test's temporary directory.
	if err != nil || !bytes.Equal(got, want) {
		t.Errorf("read after comparison: got (%q, %v), want %q", got, err, want)
	}
}

func TestCobraHelpAndSuggestion(t *testing.T) {
	t.Parallel()

	var state fixtureState

	stdout, stderr, err := state.execute(t.Context(), nil, "repo", "item", viewName, "--help")
	if stderr != "" || err != nil {
		t.Fatalf("help: stderr = %q, error = %v, want neither", stderr, err)
	}

	err = testkit.CompareGolden("testdata/cobra/help.golden", []byte(stdout))
	if err != nil {
		t.Fatal(err)
	}

	stdout, stderr, err = state.execute(t.Context(), nil, "rep", "item", viewName)
	if stdout != "" || err == nil {
		t.Fatalf("typo: stdout = %q, error = %v, want an error and empty stdout", stdout, err)
	}

	err = testkit.CompareGolden("testdata/cobra/typo.stderr.golden", []byte(stderr))
	if err != nil {
		t.Fatal(err)
	}

	if state.calls != 0 {
		t.Errorf("help or typo dispatched %d commands, want zero", state.calls)
	}
}

func TestCobraJSONWithIdleStdin(t *testing.T) {
	t.Parallel()

	synctest.Test(t, func(t *testing.T) {
		stdin, writer := io.Pipe()
		defer func() {
			err := writer.Close()
			if err != nil {
				t.Error(err)
			}
		}()

		done := make(chan struct{})

		go func() {
			defer close(done)

			var state fixtureState

			stdout, stderr, err := state.execute(t.Context(), stdin, "repo", "item", "show", "--json")
			if stderr != "" || err != nil || state.calls != 1 {
				t.Errorf("JSON = (%q, %q, %v), dispatched %d commands", stdout, stderr, err, state.calls)
			}

			var result map[string]string

			decodeErr := json.Unmarshal([]byte(stdout), &result)
			if decodeErr != nil || result["name"] != "example" {
				t.Errorf("JSON = %q, want an example item (decode error: %v)", stdout, decodeErr)
			}
		}()

		synctest.Wait()

		select {
		case <-done:
		default:
			t.Error("JSON command blocked on open, idle stdin")
		}
	})
}

func TestCobraReplay(t *testing.T) {
	t.Parallel()

	var steps []struct {
		Args   []string `json:"args"`
		Stdout string   `json:"stdout"`
		Stderr string   `json:"stderr"`
		Writes []string `json:"writes"`
	}

	data, readErr := os.ReadFile("testdata/cobra/replay.json")
	if readErr != nil {
		t.Fatal(readErr)
	}

	decodeErr := json.Unmarshal(data, &steps)
	if decodeErr != nil {
		t.Fatal(decodeErr)
	}

	var state fixtureState

	for _, step := range steps {
		stdout, stderr, err := state.execute(t.Context(), nil, step.Args...)
		if stdout != step.Stdout || stderr != step.Stderr || err != nil || !slices.Equal(state.writes, step.Writes) {
			t.Fatalf("replay %v = (%q, %q, %v, writes %v), want (%q, %q, nil, writes %v)",
				step.Args, stdout, stderr, err, state.writes, step.Stdout, step.Stderr, step.Writes)
		}
	}
}
