// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// cspell:words wftest

package wftest_test

import (
	"fmt"
	"os"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
	"go.temporal.io/sdk/temporal"
	"go.temporal.io/sdk/workflow"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/contracts"
	"go.tbhb.dev/tbhbdev/factory/workflows/internal/wftest"
)

const repository = "example/widgets"

func readPRWorkflow(ctx workflow.Context, pullRequest contracts.PRID) (wftest.PRSnapshot, error) {
	var retryPolicy temporal.RetryPolicy

	retryPolicy.MaximumAttempts = 1

	var activityOptions workflow.ActivityOptions

	activityOptions.StartToCloseTimeout = time.Minute
	activityOptions.RetryPolicy = &retryPolicy
	ctx = workflow.WithActivityOptions(ctx, activityOptions)

	var snapshot wftest.PRSnapshot

	err := workflow.ExecuteActivity(ctx, wftest.ReadPRActivity, pullRequest).Get(ctx, &snapshot)
	if err != nil {
		return snapshot, fmt.Errorf("read PR: %w", err)
	}

	return snapshot, nil
}

func readPRSequenceWorkflow(ctx workflow.Context, pullRequest contracts.PRID) ([]wftest.PRSnapshot, error) {
	const sequenceReads = 3

	var activityOptions workflow.ActivityOptions

	activityOptions.StartToCloseTimeout = time.Minute
	ctx = workflow.WithActivityOptions(ctx, activityOptions)

	snapshots := make([]wftest.PRSnapshot, 0, sequenceReads)

	for range sequenceReads {
		var snapshot wftest.PRSnapshot

		err := workflow.ExecuteActivity(ctx, wftest.ReadPRActivity, pullRequest).Get(ctx, &snapshot)
		if err != nil {
			return nil, fmt.Errorf("read PR sequence: %w", err)
		}

		snapshots = append(snapshots, snapshot)
	}

	return snapshots, nil
}

func noopWorkflow(_ workflow.Context, _ contracts.PRID) (wftest.PRSnapshot, error) {
	var empty wftest.PRSnapshot

	return empty, nil
}

func TestEnvScriptsGitHubPRReads(t *testing.T) {
	t.Parallel()

	pullRequest := contracts.PRID{Repository: repository, Number: 34}
	draft := wftest.PRSnapshot{HeadSHA: "aaaa1111", Author: "octo", Draft: true, Closed: false, Merged: false}
	ready := wftest.PRSnapshot{HeadSHA: "bbbb2222", Author: "octo", Draft: false, Closed: false, Merged: false}

	env := wftest.NewEnv()
	env.RegisterWorkflow(readPRSequenceWorkflow)
	env.ScriptPR(pullRequest, draft, ready)

	env.ExecuteWorkflow(readPRSequenceWorkflow, pullRequest)
	require.NoError(t, env.GetWorkflowError())

	var got []wftest.PRSnapshot

	require.NoError(t, env.GetWorkflowResult(&got))
	require.Equal(t, []wftest.PRSnapshot{draft, ready, ready}, got)

	unscripted := wftest.NewEnv()
	unscripted.RegisterWorkflow(readPRWorkflow)
	unscripted.ExecuteWorkflow(readPRWorkflow, pullRequest)
	require.ErrorContains(t, unscripted.GetWorkflowError(), wftest.ErrPRNotScripted.Error())
}

func TestEnvsKeepSeparateState(t *testing.T) {
	t.Parallel()

	shared := contracts.PRID{Repository: repository, Number: 34}
	extra := contracts.PRID{Repository: repository, Number: 99}

	wantFirst := wftest.PRSnapshot{HeadSHA: "1111aaaa", Author: "alice", Draft: false, Closed: false, Merged: false}
	wantSecond := wftest.PRSnapshot{HeadSHA: "2222bbbb", Author: "bob", Draft: true, Closed: false, Merged: false}
	wantExtra := wftest.PRSnapshot{HeadSHA: "3333cccc", Author: "carol", Draft: false, Closed: true, Merged: true}

	first := wftest.NewEnv()
	second := wftest.NewEnv()

	first.RegisterWorkflow(readPRWorkflow)
	second.RegisterWorkflow(readPRWorkflow)

	first.ScriptPR(shared, wantFirst)
	first.ScriptPR(extra, wantExtra)
	second.ScriptPR(shared, wantSecond)

	first.ExecuteWorkflow(readPRWorkflow, shared)
	second.ExecuteWorkflow(readPRWorkflow, shared)

	require.NoError(t, first.GetWorkflowError())
	require.NoError(t, second.GetWorkflowError())

	var gotFirst, gotSecond wftest.PRSnapshot

	require.NoError(t, first.GetWorkflowResult(&gotFirst))
	require.NoError(t, second.GetWorkflowResult(&gotSecond))
	require.Equal(t, wantFirst, gotFirst)
	require.Equal(t, wantSecond, gotSecond)

	gotExtra, err := first.ReadPR(t.Context(), extra)
	require.NoError(t, err)
	require.Equal(t, wantExtra, gotExtra)

	_, err = second.ReadPR(t.Context(), extra)
	require.ErrorIs(t, err, wftest.ErrPRNotScripted)

	history, err := os.ReadFile("testdata/pr_read_history.json")
	require.NoError(t, err)

	var registerOptions workflow.RegisterOptions

	registerOptions.Name = "ReadPRWorkflow"
	first.RegisterWorkflowWithOptions(readPRWorkflow, registerOptions)

	require.NoError(t, first.Replay(history))
	require.ErrorContains(t, second.Replay(history), "replay workflow history")
}

func TestEnvReplay(t *testing.T) {
	t.Parallel()

	history, err := os.ReadFile("testdata/pr_read_history.json")
	require.NoError(t, err)

	var registerOptions workflow.RegisterOptions

	registerOptions.Name = "ReadPRWorkflow"

	env := wftest.NewEnv()
	env.RegisterWorkflowWithOptions(readPRWorkflow, registerOptions)
	require.NoError(t, env.Replay(history))

	mismatch := wftest.NewEnv()
	mismatch.RegisterWorkflowWithOptions(noopWorkflow, registerOptions)
	require.ErrorContains(t, mismatch.Replay(history), "replay workflow history")

	require.ErrorContains(t, env.Replay([]byte("{not-json")), "decode workflow history")
}
