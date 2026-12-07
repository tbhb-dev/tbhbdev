// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package testkit_test

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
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
	annOp        = "operation"
)

type fixtureState struct {
	applied map[string]bool
	effects int
	ran     bool
}

func newCmd(use, short string) *cobra.Command {
	cmd := new(cobra.Command)
	cmd.Use = use
	cmd.Short = short

	return cmd
}

func writeLine(out io.Writer, line string) error {
	_, err := fmt.Fprintln(out, line)
	if err != nil {
		return fmt.Errorf("write %q: %w", line, err)
	}

	return nil
}

func newFixtureTree(state *fixtureState) *cobra.Command {
	root := newCmd("demo", "Demo command tree")
	root.PersistentFlags().Bool("verbose", false, "enable verbose output")

	var jsonOut, dryRun bool

	view := newCmd(cmdView, "View a repository record")
	view.Annotations = map[string]string{annOp: "repo.view"}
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

		return writeLine(cmd.OutOrStdout(), "repo: tbhbdev")
	}

	apply := newCmd(cmdApply, "Apply a record change")
	apply.Annotations = map[string]string{annOp: "repo.apply"}
	apply.Flags().BoolVar(&dryRun, "dry-run", false, "preview without writing")
	apply.RunE = func(cmd *cobra.Command, _ []string) error {
		state.ran = true

		err := writeLine(cmd.ErrOrStderr(), "progress: applying item-1")
		if err != nil {
			return err
		}

		msg := "applied item-1"
		if dryRun {
			msg = "would apply item-1"
		} else if !state.applied["item-1"] {
			state.applied["item-1"] = true
			state.effects++
		}

		return writeLine(cmd.OutOrStdout(), msg)
	}

	repo := newCmd(cmdRepo, "Manage repositories")
	repo.AddCommand(view, apply)
	root.AddCommand(repo)

	return root
}

func TestCheckTree(t *testing.T) {
	t.Parallel()

	err := testkit.CheckTree(
		newFixtureTree(&fixtureState{applied: map[string]bool{}, effects: 0, ran: false}),
		testMaxDepth,
	)
	if err != nil {
		t.Fatalf("CheckTree: %v", err)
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
				deep := newCmd("extra", "Extra")
				deep.AddCommand(newCmd("leaf", "Too deep"))
				repoCmd.AddCommand(deep)
			},
		},
		{
			name:    "duplicate operation",
			wantErr: testkit.ErrDuplicateOperation,
			mutate: func(repoCmd *cobra.Command) {
				dup := newCmd("show", "Dup")
				dup.Annotations = map[string]string{annOp: "repo.view"}
				repoCmd.AddCommand(dup)
			},
		},
		{
			name:    "conflicting flags",
			wantErr: testkit.ErrFlagConflict,
			mutate: func(repoCmd *cobra.Command) {
				conflict := newCmd("check", "Conflict")
				conflict.Flags().String("verbose", "", "shadows persistent flag")
				repoCmd.AddCommand(conflict)
			},
		},
	}

	for _, testCase := range cases {
		t.Run(testCase.name, func(t *testing.T) {
			t.Parallel()

			root := newFixtureTree(&fixtureState{applied: map[string]bool{}, effects: 0, ran: false})

			repoCmd, _, findErr := root.Find([]string{cmdRepo})
			if findErr != nil {
				t.Fatalf("Find: %v", findErr)
			}

			testCase.mutate(repoCmd)

			checkErr := testkit.CheckTree(root, testMaxDepth)
			if !errors.Is(checkErr, testCase.wantErr) {
				t.Fatalf("CheckTree = %v, want %v", checkErr, testCase.wantErr)
			}
		})
	}
}

func TestCobraUX(t *testing.T) {
	t.Parallel()

	typoState := &fixtureState{applied: map[string]bool{}, effects: 0, ran: false}
	testkit.AssertTypoSuggestion(t, newFixtureTree(typoState), []string{"rpo"}, cmdRepo, &typoState.ran)

	root := newFixtureTree(&fixtureState{applied: map[string]bool{}, effects: 0, ran: false})
	helpGolden := filepath.Join("testdata", "help.golden")
	testkit.AssertStreamsGolden(t, root, []string{cmdRepo, cmdView, "--help"}, helpGolden, "")
	testkit.AssertStreamsGolden(
		t,
		root,
		[]string{cmdRepo, cmdApply},
		filepath.Join("testdata", "stdout.golden"),
		filepath.Join("testdata", "stderr.golden"),
	)

	jsonRoot := newFixtureTree(&fixtureState{applied: map[string]bool{}, effects: 0, ran: false})

	var out bytes.Buffer

	jsonRoot.SetOut(&out)
	jsonRoot.SetErr(&bytes.Buffer{})
	jsonRoot.SetArgs([]string{cmdRepo, cmdView, "--json"})

	err := jsonRoot.Execute()
	if err != nil {
		t.Fatalf("Execute: %v", err)
	}

	if parsed := testkit.AssertJSON(t, out.Bytes()); parsed["name"] != "tbhbdev" {
		t.Fatalf("parsed[name] = %v, want tbhbdev", parsed["name"])
	}

	testkit.AssertIdleStdin(t, jsonRoot, []string{cmdRepo, cmdView, "--json"}, time.Second)

	dryState := &fixtureState{applied: map[string]bool{}, effects: 0, ran: false}
	testkit.AssertDryRun(t, newFixtureTree(dryState), []string{cmdRepo, cmdApply, "--dry-run"}, func() int {
		return dryState.effects
	})

	replayState := &fixtureState{applied: map[string]bool{}, effects: 0, ran: false}
	testkit.AssertReplay(t, newFixtureTree(replayState), []string{cmdRepo, cmdApply}, func() int {
		return replayState.effects
	})
}
