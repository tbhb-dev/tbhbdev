// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// cspell:words wftest

// Package wftest provides an isolated Temporal workflow test harness with scripted GitHub PR reads and replay.
package wftest

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"slices"
	"sync"

	"go.temporal.io/sdk/activity"
	"go.temporal.io/sdk/client"
	"go.temporal.io/sdk/testsuite"
	"go.temporal.io/sdk/worker"
	"go.temporal.io/sdk/workflow"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/contracts"
)

// ReadPRActivity is the Temporal activity name registered for scripted GitHub PR reads.
const ReadPRActivity = "ReadPR"

// ErrPRNotScripted reports a ReadPR call for a pull request without scripted state in the environment.
var ErrPRNotScripted = errors.New("wftest: pull request not scripted")

// PRSnapshot holds the scripted GitHub PR fields returned by ReadPR.
type PRSnapshot struct {
	HeadSHA string `json:"headSha"`
	Author  string `json:"author"`
	Draft   bool   `json:"draft"`
	Closed  bool   `json:"closed"`
	Merged  bool   `json:"merged"`
}

// Env wraps an isolated Temporal test workflow environment, a replay worker, and scripted GitHub PR reads.
type Env struct {
	*testsuite.TestWorkflowEnvironment

	replayer worker.WorkflowReplayer
	reads    map[contracts.PRID][]PRSnapshot
	mu       sync.Mutex
}

// NewEnv creates an isolated workflow test environment with scripted GitHub PR read support.
func NewEnv() *Env {
	var suite testsuite.WorkflowTestSuite

	env := new(Env)
	env.TestWorkflowEnvironment = suite.NewTestWorkflowEnvironment()
	env.replayer = worker.NewWorkflowReplayer()
	env.reads = make(map[contracts.PRID][]PRSnapshot)

	var activityOptions activity.RegisterOptions

	activityOptions.Name = ReadPRActivity
	env.RegisterActivityWithOptions(env.ReadPR, activityOptions)

	return env
}

// ScriptPR configures one or more snapshots returned on successive ReadPR calls for pullRequest.
// Once all snapshots have been consumed, ReadPR keeps returning the final snapshot.
func (e *Env) ScriptPR(pullRequest contracts.PRID, first PRSnapshot, rest ...PRSnapshot) {
	e.mu.Lock()
	defer e.mu.Unlock()

	e.reads[pullRequest] = slices.Concat([]PRSnapshot{first}, rest)
}

// ReadPR returns the next scripted snapshot for pullRequest, repeating the last snapshot once reached.
func (e *Env) ReadPR(_ context.Context, pullRequest contracts.PRID) (PRSnapshot, error) {
	e.mu.Lock()
	defer e.mu.Unlock()

	queue := e.reads[pullRequest]
	if len(queue) == 0 {
		var empty PRSnapshot

		return empty, fmt.Errorf("%w: %s#%d", ErrPRNotScripted, pullRequest.Repository, pullRequest.Number)
	}

	snapshot := queue[0]
	if len(queue) > 1 {
		e.reads[pullRequest] = queue[1:]
	}

	return snapshot, nil
}

// RegisterWorkflow registers workflowFn on both the test environment and its replayer.
func (e *Env) RegisterWorkflow(workflowFn any) {
	e.TestWorkflowEnvironment.RegisterWorkflow(workflowFn)
	e.replayer.RegisterWorkflow(workflowFn)
}

// RegisterWorkflowWithOptions registers workflowFn with options on both the test environment and its replayer.
func (e *Env) RegisterWorkflowWithOptions(workflowFn any, options workflow.RegisterOptions) {
	e.TestWorkflowEnvironment.RegisterWorkflowWithOptions(workflowFn, options)
	e.replayer.RegisterWorkflowWithOptions(workflowFn, options)
}

// Replay decodes a Temporal JSON workflow history and replays it against the workflows registered on e.
func (e *Env) Replay(historyJSON []byte) error {
	var options client.HistoryJSONOptions

	history, err := client.HistoryFromJSON(bytes.NewReader(historyJSON), options)
	if err != nil {
		return fmt.Errorf("decode workflow history: %w", err)
	}

	err = e.replayer.ReplayWorkflowHistory(nil, history)
	if err != nil {
		return fmt.Errorf("replay workflow history: %w", err)
	}

	return nil
}
