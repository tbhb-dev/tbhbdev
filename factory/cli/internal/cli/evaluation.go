// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"time"

	"github.com/spf13/cobra"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/evaluation"
)

const (
	evalDirMode  os.FileMode = 0o750
	evalFileMode os.FileMode = 0o600
	evalTwoArgs              = 2
)

type freezePlan struct {
	FrozenAt     time.Time               `json:"frozenAt"`
	Assignments  []evaluation.Assignment `json:"assignments"`
	SuiteID      string                  `json:"suiteId"`
	SuiteVersion string                  `json:"suiteVersion"`
	Calibration  evaluation.Calibration  `json:"calibration"`
}

func runEvaluation(ctx context.Context, command CommandInvocation) int {
	inv := command.Invocation
	cmd := new(cobra.Command)
	cmd.Use = evaluationCommand
	cmd.Short = "Manage evaluation runs and evidence"
	cmd.SilenceErrors = true
	cmd.SilenceUsage = true
	cmd.SetArgs(inv.Args)
	cmd.SetIn(inv.Stdin)
	cmd.SetOut(inv.Stdout)
	cmd.SetErr(inv.Stderr)
	cmd.AddCommand(
		evalLeaf("freeze STATE", "Freeze an evaluation plan into a state file",
			cobra.ExactArgs(1), runEvalFreeze),
		evalLeaf("record-run STATE", "Record an execution attempt for a frozen assignment",
			cobra.ExactArgs(1), runEvalRecordRun),
		evalLeaf("record-repeat STATE", "Record a blinded judge repeat for a completed run",
			cobra.ExactArgs(1), runEvalRecordRepeat),
		evalLeaf("judge STATE RUN_ID", "Compute and record the verdict for a completed run",
			cobra.ExactArgs(evalTwoArgs), runEvalJudge),
		evalLeaf("pending STATE", "List assignments without a completed run",
			cobra.ExactArgs(1), runEvalPending),
		evalLeaf("export STATE", "Export durable evaluation evidence as JSON",
			cobra.ExactArgs(1), runEvalExport),
		evalLeaf("rerun EXPORT", "Rerun judgments from an exported evidence file",
			cobra.ExactArgs(1), runEvalRerun),
	)

	return writeResult(inv.Stderr, cmd.ExecuteContext(ctx))
}

func evalLeaf(
	use, short string,
	args cobra.PositionalArgs,
	run func(*cobra.Command, []string) error,
) *cobra.Command {
	leaf := new(cobra.Command)
	leaf.Use = use
	leaf.Short = short
	leaf.Args = args
	leaf.RunE = run

	return leaf
}

func runEvalFreeze(cmd *cobra.Command, args []string) error {
	var plan freezePlan

	err := decodeEvalJSON(cmd.InOrStdin(), &plan)
	if err != nil {
		return err
	}

	state, err := loadEvalState(args[0])
	if err != nil && !errors.Is(err, fs.ErrNotExist) {
		return err
	}

	frozenAt := plan.FrozenAt
	if frozenAt.IsZero() {
		frozenAt = time.Now().UTC()
	}

	err = state.Freeze(plan.SuiteID, plan.SuiteVersion, plan.Calibration, plan.Assignments, frozenAt)
	if err != nil {
		return fmt.Errorf("freeze evaluation plan: %w", err)
	}

	err = saveEvalState(args[0], state)
	if err != nil {
		return err
	}

	return writeEvalJSON(cmd.OutOrStdout(), state.Frozen)
}

func runEvalRecordRun(cmd *cobra.Command, args []string) error {
	state, err := loadEvalState(args[0])
	if err != nil {
		return err
	}

	var run evaluation.Run

	err = decodeEvalJSON(cmd.InOrStdin(), &run)
	if err != nil {
		return err
	}

	recorded, err := state.RecordRun(run)
	if err != nil {
		return fmt.Errorf("record evaluation run: %w", err)
	}

	err = saveEvalState(args[0], state)
	if err != nil {
		return err
	}

	return writeEvalJSON(cmd.OutOrStdout(), recorded)
}

func runEvalRecordRepeat(cmd *cobra.Command, args []string) error {
	state, err := loadEvalState(args[0])
	if err != nil {
		return err
	}

	var rep evaluation.JudgeRepeat

	err = decodeEvalJSON(cmd.InOrStdin(), &rep)
	if err != nil {
		return err
	}

	err = state.RecordRepeat(rep)
	if err != nil {
		return fmt.Errorf("record judge repeat: %w", err)
	}

	err = saveEvalState(args[0], state)
	if err != nil {
		return err
	}

	return writeEvalJSON(cmd.OutOrStdout(), rep)
}

func runEvalJudge(cmd *cobra.Command, args []string) error {
	state, err := loadEvalState(args[0])
	if err != nil {
		return err
	}

	verdict, err := state.Judge(args[1])
	if err != nil {
		return fmt.Errorf("judge evaluation run: %w", err)
	}

	err = saveEvalState(args[0], state)
	if err != nil {
		return err
	}

	return writeEvalJSON(cmd.OutOrStdout(), verdict)
}

func runEvalPending(cmd *cobra.Command, args []string) error {
	state, err := loadEvalState(args[0])
	if err != nil {
		return err
	}

	pending, err := state.Pending()
	if err != nil {
		return fmt.Errorf("list pending assignments: %w", err)
	}

	if pending == nil {
		pending = []evaluation.Assignment{}
	}

	return writeEvalJSON(cmd.OutOrStdout(), pending)
}

func runEvalExport(cmd *cobra.Command, args []string) error {
	state, err := loadEvalState(args[0])
	if err != nil {
		return err
	}

	raw, err := state.Export()
	if err != nil {
		return fmt.Errorf("export evaluation state: %w", err)
	}

	_, err = fmt.Fprintf(cmd.OutOrStdout(), "%s\n", raw)
	if err != nil {
		return fmt.Errorf("write evaluation export: %w", err)
	}

	return nil
}

func runEvalRerun(cmd *cobra.Command, args []string) error {
	raw, err := os.ReadFile(filepath.Clean(args[0]))
	if err != nil {
		return fmt.Errorf("read evaluation export: %w", err)
	}

	verdicts, err := evaluation.Rerun(raw)
	if err != nil {
		return fmt.Errorf("rerun evaluation export: %w", err)
	}

	return writeEvalJSON(cmd.OutOrStdout(), verdicts)
}

func loadEvalState(path string) (evaluation.State, error) {
	raw, err := os.ReadFile(filepath.Clean(path))
	if err != nil {
		return evaluation.State{}, fmt.Errorf("read evaluation state: %w", err)
	}

	var state evaluation.State

	err = json.Unmarshal(raw, &state)
	if err != nil {
		return evaluation.State{}, fmt.Errorf("decode evaluation state: %w", err)
	}

	return state, nil
}

func saveEvalState(path string, state evaluation.State) error {
	raw, err := state.Export()
	if err != nil {
		return fmt.Errorf("export evaluation state: %w", err)
	}

	clean := filepath.Clean(path)
	dir := filepath.Dir(clean)

	err = os.MkdirAll(dir, evalDirMode)
	if err != nil {
		return fmt.Errorf("create evaluation folder: %w", err)
	}

	temp, err := os.CreateTemp(dir, ".evaluation-*.tmp")
	if err != nil {
		return fmt.Errorf("create temporary evaluation file: %w", err)
	}

	err = publishEvalFile(temp, raw, clean)
	if err != nil {
		removeErr := os.Remove(temp.Name())
		if removeErr != nil && !errors.Is(removeErr, fs.ErrNotExist) {
			err = errors.Join(err, removeErr)
		}

		return fmt.Errorf("write evaluation state: %w", err)
	}

	return nil
}

func publishEvalFile(temp *os.File, data []byte, path string) error {
	_, err := temp.Write(data)

	closeErr := temp.Close()
	if err == nil {
		err = closeErr
	}

	if err == nil {
		err = os.Chmod(temp.Name(), evalFileMode)
	}

	if err == nil {
		err = os.Rename(temp.Name(), path)
	}

	if err != nil {
		return fmt.Errorf("publish evaluation file: %w", err)
	}

	return nil
}

func decodeEvalJSON[T any](in io.Reader, dst *T) error {
	err := json.NewDecoder(in).Decode(dst)
	if err != nil {
		return fmt.Errorf("decode evaluation input: %w", err)
	}

	return nil
}

func writeEvalJSON(out io.Writer, value any) error {
	err := json.NewEncoder(out).Encode(value)
	if err != nil {
		return fmt.Errorf("write evaluation output: %w", err)
	}

	return nil
}
