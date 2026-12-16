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
	"syscall"
	"time"

	"github.com/spf13/cobra"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/evaluation"
)

const (
	evalDirMode  os.FileMode = 0o750
	evalFileMode os.FileMode = 0o600
	evalTwoArgs              = 2
)

var _ error = syscall.Errno(0)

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
		evalLeaf("freeze STATE", "Freeze an evaluation plan", cobra.ExactArgs(1), runEvalFreeze),
		evalLeaf("record-run STATE", "Record an execution attempt", cobra.ExactArgs(1), runEvalRecordRun),
		evalLeaf("record-repeat STATE", "Record a blinded judge repeat", cobra.ExactArgs(1), runEvalRecordRepeat),
		evalLeaf("judge STATE RUN_ID", "Compute a run verdict", cobra.ExactArgs(evalTwoArgs), runEvalJudge),
		evalLeaf("pending STATE", "List uncompleted assignments", cobra.ExactArgs(1), runEvalPending),
		evalLeaf("export STATE", "Export durable evaluation evidence", cobra.ExactArgs(1), runEvalExport),
		evalLeaf("rerun EXPORT", "Rerun verdicts from an export", cobra.ExactArgs(1), runEvalRerun),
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

	decodeErr := decodeEvalJSON(cmd.InOrStdin(), &plan)
	if decodeErr != nil {
		return decodeErr
	}

	path := filepath.Clean(args[0])

	mkdirErr := os.MkdirAll(filepath.Dir(path), evalDirMode)
	if mkdirErr != nil {
		return fmt.Errorf("create evaluation folder: %w", mkdirErr)
	}

	return writeEvalUpdate(cmd.OutOrStdout(), path, func() (any, error) {
		state, err := loadEvalState(path)
		if err != nil && !errors.Is(err, fs.ErrNotExist) {
			return nil, err
		}

		frozenAt := plan.FrozenAt
		if frozenAt.IsZero() {
			frozenAt = time.Now().UTC()
		}

		err = state.Freeze(plan.SuiteID, plan.SuiteVersion, plan.Calibration, plan.Assignments, frozenAt)
		if err != nil {
			return nil, fmt.Errorf("freeze evaluation plan: %w", err)
		}

		return state.Frozen, saveEvalState(path, state)
	})
}

func runEvalRecordRun(cmd *cobra.Command, args []string) error {
	var run evaluation.Run

	err := decodeEvalJSON(cmd.InOrStdin(), &run)
	if err != nil {
		return err
	}

	return mutateEvalState(cmd.OutOrStdout(), args[0], func(state *evaluation.State) (any, error) {
		return state.RecordRun(run)
	})
}

func runEvalRecordRepeat(cmd *cobra.Command, args []string) error {
	var rep evaluation.JudgeRepeat

	err := decodeEvalJSON(cmd.InOrStdin(), &rep)
	if err != nil {
		return err
	}

	return mutateEvalState(cmd.OutOrStdout(), args[0], func(state *evaluation.State) (any, error) {
		return rep, state.RecordRepeat(rep)
	})
}

func runEvalJudge(cmd *cobra.Command, args []string) error {
	return mutateEvalState(cmd.OutOrStdout(), args[0], func(state *evaluation.State) (any, error) {
		return state.Judge(args[1])
	})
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

func mutateEvalState(out io.Writer, path string, mutate func(*evaluation.State) (any, error)) error {
	return writeEvalUpdate(out, path, func() (any, error) {
		state, err := loadEvalState(path)
		if err != nil {
			return nil, err
		}

		result, err := mutate(&state)
		if err != nil {
			return nil, fmt.Errorf("update evaluation state: %w", err)
		}

		return result, saveEvalState(path, state)
	})
}

func writeEvalUpdate(out io.Writer, path string, update func() (any, error)) error {
	// The directory inode stays in place across state-file replacements.
	dir, err := os.Open(filepath.Dir(filepath.Clean(path)))
	if err != nil {
		return fmt.Errorf("open evaluation folder: %w", err)
	}

	for {
		err = syscall.Flock(int(dir.Fd()), syscall.LOCK_EX)
		if !errors.Is(err, syscall.EINTR) {
			break
		}
	}

	if err != nil {
		return errors.Join(fmt.Errorf("lock evaluation folder: %w", err), dir.Close())
	}

	result, updateErr := update()

	err = errors.Join(updateErr, dir.Close())
	if err != nil {
		return err
	}

	return writeEvalJSON(out, result)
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
	if err == nil {
		err = temp.Chmod(evalFileMode)
	}

	if err == nil {
		err = temp.Sync()
	}

	closeErr := temp.Close()
	if err == nil {
		err = closeErr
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
	dec := json.NewDecoder(in)
	dec.DisallowUnknownFields()

	err := dec.Decode(dst)
	if err != nil {
		return fmt.Errorf("decode evaluation input: %w", err)
	}

	var extra any

	err = dec.Decode(&extra)
	if !errors.Is(err, io.EOF) {
		return fmt.Errorf("decode evaluation input: %w", evaluation.ErrInvalid)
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
