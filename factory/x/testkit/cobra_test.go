// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package testkit_test

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"path/filepath"
	"testing"
	"time"

	"github.com/spf13/cobra"

	"go.tbhb.dev/tbhbdev/factory/x/testkit"
)

const (
	testMaxDepth = 2
	cmdRepo      = "repo"
	cmdView      = "view"
	cmdApply     = "apply"
	annOperation = "operation"
)

type fixtureState struct {
	applied map[string]bool
	effects int
	ran     bool
}

func newFixtureState() *fixtureState {
	return &fixtureState{applied: map[string]bool{}, effects: 0, ran: false}
}

func newCmd(use, short string) *cobra.Command {
	cmd := new(cobra.Command)
	cmd.Use = use
	cmd.Short = short

	return cmd
}

func newFixtureTree(state *fixtureState) *cobra.Command {
	root := newCmd("demo", "Demo command tree")
	root.PersistentFlags().Bool("verbose", false, "enable verbose output")

	var jsonOut, dryRun bool

	view := newCmd(cmdView, "View a repository record")
	view.Annotations = map[string]string{annOperation: "repo.view"}
	view.Flags().BoolVar(&jsonOut, "json", false, "write JSON output")
	view.RunE = func(cmd *cobra.Command, _ []string) error {
		state.ran = true

		if jsonOut {
			err := json.NewEncoder(cmd.OutOrStdout()).Encode(map[string]any{"name": "tbhbdev"})
			if err != nil {
				return fmt.Errorf("encode json: %w", err)
			}

			return nil
		}

		_, err := fmt.Fprintln(cmd.OutOrStdout(), "repo: tbhbdev")
		if err != nil {
			return fmt.Errorf("write view output: %w", err)
		}

		return nil
	}

	apply := newCmd(cmdApply, "Apply a record change")
	apply.Annotations = map[string]string{annOperation: "repo.apply"}
	apply.Flags().BoolVar(&dryRun, "dry-run", false, "preview without writing")
	apply.RunE = func(cmd *cobra.Command, _ []string) error {
		state.ran = true

		_, err := fmt.Fprintln(cmd.ErrOrStderr(), "progress: applying item-1")
		if err != nil {
			return fmt.Errorf("write progress: %w", err)
		}

		msg := "applied item-1"
		if dryRun {
			msg = "would apply item-1"
		} else if !state.applied["item-1"] {
			state.applied["item-1"] = true
			state.effects++
		}

		_, err = fmt.Fprintln(cmd.OutOrStdout(), msg)
		if err != nil {
			return fmt.Errorf("write apply output: %w", err)
		}

		return nil
	}

	repo := newCmd(cmdRepo, "Manage repositories")
	repo.AddCommand(view, apply)
	root.AddCommand(repo)

	return root
}

func TestCheckTree(t *testing.T) {
	t.Parallel()

	err := testkit.CheckTree(newFixtureTree(newFixtureState()), testMaxDepth)
	if err != nil {
		t.Fatalf("CheckTree returned unexpected error: %v", err)
	}

	cases := []struct {
		wantErr error
		mutate  func(*cobra.Command)
		name    string
	}{
		{
			name:    "excess depth",
			wantErr: testkit.ErrExcessDepth,
			mutate: func(repoCmd *cobra.Command) {
				deep := newCmd("extra", "Extra group")
				deep.AddCommand(newCmd("leaf", "Too deep"))
				repoCmd.AddCommand(deep)
			},
		},
		{
			name:    "duplicate operation",
			wantErr: testkit.ErrDuplicateOperation,
			mutate: func(repoCmd *cobra.Command) {
				dup := newCmd("show", "Duplicate operation")
				dup.Annotations = map[string]string{annOperation: "repo.view"}
				repoCmd.AddCommand(dup)
			},
		},
		{
			name:    "conflicting flags",
			wantErr: testkit.ErrFlagConflict,
			mutate: func(repoCmd *cobra.Command) {
				conflict := newCmd("check", "Conflicting flag")
				conflict.Flags().String("verbose", "", "shadows persistent bool flag")
				repoCmd.AddCommand(conflict)
			},
		},
	}

	for _, testCase := range cases {
		t.Run(testCase.name, func(t *testing.T) {
			t.Parallel()

			root := newFixtureTree(newFixtureState())

			repoCmd, _, findErr := root.Find([]string{cmdRepo})
			if findErr != nil {
				t.Fatalf("Find(repo): %v", findErr)
			}

			testCase.mutate(repoCmd)

			checkErr := testkit.CheckTree(root, testMaxDepth)
			if !errors.Is(checkErr, testCase.wantErr) {
				t.Fatalf("CheckTree error = %v, want %v", checkErr, testCase.wantErr)
			}
		})
	}
}

func TestCobraUX(t *testing.T) {
	t.Parallel()

	t.Run("typo suggestion runs nothing", func(t *testing.T) {
		t.Parallel()

		state := newFixtureState()
		testkit.AssertTypoSuggestion(t, newFixtureTree(state), []string{"rpo"}, cmdRepo, &state.ran)
	})

	t.Run("help and stream golden files", func(t *testing.T) {
		t.Parallel()

		root := newFixtureTree(newFixtureState())
		helpGolden := filepath.Join("testdata", "help.golden")
		testkit.AssertStreamsGolden(t, root, []string{cmdRepo, cmdView, "--help"}, helpGolden, "")
		testkit.AssertStreamsGolden(
			t,
			root,
			[]string{cmdRepo, cmdApply},
			filepath.Join("testdata", "stdout.golden"),
			filepath.Join("testdata", "stderr.golden"),
		)
	})

	t.Run("json and idle stdin", func(t *testing.T) {
		t.Parallel()

		root := newFixtureTree(newFixtureState())

		var out bytes.Buffer

		root.SetOut(&out)
		root.SetErr(&bytes.Buffer{})
		root.SetArgs([]string{cmdRepo, cmdView, "--json"})

		err := root.Execute()
		if err != nil {
			t.Fatalf("Execute returned error: %v", err)
		}

		if parsed := testkit.AssertJSON(t, out.Bytes()); parsed["name"] != "tbhbdev" {
			t.Fatalf("parsed[name] = %v, want tbhbdev", parsed["name"])
		}

		testkit.AssertIdleStdin(t, root, []string{cmdRepo, cmdView, "--json"}, time.Second)
	})

	t.Run("dry-run and replay", func(t *testing.T) {
		t.Parallel()

		dryState := newFixtureState()
		testkit.AssertDryRun(t, newFixtureTree(dryState), []string{cmdRepo, cmdApply, "--dry-run"}, func() int {
			return dryState.effects
		})

		replayState := newFixtureState()
		testkit.AssertReplay(t, newFixtureTree(replayState), []string{cmdRepo, cmdApply}, func() int {
			return replayState.effects
		})
	})
}
