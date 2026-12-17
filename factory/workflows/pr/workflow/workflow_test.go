// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package workflow_test

import (
	"io"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/stretchr/testify/mock"
	"github.com/stretchr/testify/require"
	"go.temporal.io/sdk/testsuite"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/contracts"
	"go.tbhb.dev/tbhbdev/factory/workflows/pr/workflow"
)

const (
	repository = "example/widgets"
	numberKey  = "number"
	openPR     = `{"state":"open","merged":false,"head":{"sha":"current"}}`
	closedPR   = `{"state":"closed","merged":false,"head":{"sha":"final"}}`
	mergedPR   = `{"state":"closed","merged":true,"head":{"sha":"final"}}`
)

func TestPRReconciliation(t *testing.T) {
	t.Parallel()

	poll := 15 * time.Minute
	cases := []struct {
		name      string
		outcome   contracts.PROutcome
		wakes     []string
		responses []string
		elapsed   time.Duration
	}{
		{"missed close", contracts.PRAbandoned, nil, []string{openPR, openPR, closedPR}, 2 * poll},
		{
			"stale and duplicate wakes",
			contracts.PRAbandoned,
			[]string{
				contracts.PROpened, contracts.PRSynchronized, contracts.PRCICompleted, contracts.PRReviewSubmitted,
				contracts.PRClosed, contracts.PRClosed,
			},
			[]string{openPR, openPR, openPR, openPR, openPR, openPR, openPR, closedPR},
			poll,
		},
		{"unavailable read", contracts.PRAbandoned, nil, []string{"", closedPR}, poll},
		{"already merged", contracts.PRMerged, nil, []string{mergedPR}, 0},
		{
			"merge observed on wake",
			contracts.PRMerged,
			[]string{contracts.PRClosed},
			[]string{openPR, mergedPR},
			time.Minute,
		},
	}

	for _, scenario := range cases {
		t.Run(scenario.name, func(t *testing.T) {
			t.Parallel()

			var suite testsuite.WorkflowTestSuite

			sink := new(eventSink)
			suite.SetLogger(sink)
			env := suite.NewTestWorkflowEnvironment()

			reader := &fixtureTransport{responses: scenario.responses, requests: nil}
			client := new(http.Client)
			client.Transport = reader

			env.RegisterActivity((&workflow.GitHubReader{Client: client}).ReadPR)
			env.RegisterWorkflow(workflow.PR)

			start := env.Now()

			for index, wake := range scenario.wakes {
				env.RegisterDelayedCallback(func() {
					env.SignalWorkflow(wake, contracts.PRClosure{
						Delivery: "duplicate", HeadSHA: "old", Merged: true,
						PR: contracts.PRID{Repository: repository, Number: 34},
					})
				}, time.Duration(index+1)*time.Minute)
			}

			var intake contracts.PRIntake

			intake.Repository = repository
			intake.Fields = map[string]string{numberKey: "34", "head_sha": "old"}

			env.ExecuteWorkflow(workflow.PR, intake)
			require.NoError(t, env.GetWorkflowError())

			var got contracts.PREnd

			require.NoError(t, env.GetWorkflowResult(&got))
			require.Equal(t, scenario.outcome, got.Outcome)
			require.Equal(t, "final", got.HeadSHA)
			require.NotEmpty(t, got.ReceiptID)
			require.Equal(t, contracts.PRID{Repository: repository, Number: 34}, got.PR)
			require.Equal(t, scenario.elapsed, env.Now().Sub(start))
			require.Len(t, reader.requests, len(scenario.responses))

			for _, request := range reader.requests {
				require.Equal(t, "GET https://api.github.com/repos/example/widgets/pulls/34", request)
			}

			require.Equal(t, []string{"pr_decided", "pr_ended"}, sink.names)
			require.Equal(t, []any{"skeleton", "skeleton"}, sink.modes)
		})
	}
}

func TestPRPollCadenceWithReadInFlight(t *testing.T) {
	t.Parallel()

	var suite testsuite.WorkflowTestSuite

	env := suite.NewTestWorkflowEnvironment()
	reader := new(workflow.GitHubReader)
	env.RegisterActivity(reader.ReadPR)
	env.RegisterWorkflow(workflow.PR)

	pullRequest := contracts.PRID{Repository: repository, Number: 34}
	open := workflow.PRSnapshot{HeadSHA: "current", Closed: false, Merged: false}
	closed := workflow.PRSnapshot{HeadSHA: "final", Closed: true, Merged: false}
	delay := 30 * time.Second

	env.OnActivity(reader.ReadPR, mock.Anything, pullRequest).Return(open, nil).Once()
	env.OnActivity(reader.ReadPR, mock.Anything, pullRequest).After(delay).Return(open, nil).Once()
	env.OnActivity(reader.ReadPR, mock.Anything, pullRequest).Return(open, nil).Once()
	env.OnActivity(reader.ReadPR, mock.Anything, pullRequest).Return(closed, nil).Once()

	poll := 15 * time.Minute
	wake := contracts.PRClosure{PR: pullRequest, Delivery: "stale", HeadSHA: "previous", Merged: true}

	env.RegisterDelayedCallback(func() {
		env.SignalWorkflow(contracts.PRClosed, wake)
	}, poll-delay/2)

	var intake contracts.PRIntake

	intake.Repository = repository
	intake.Fields = map[string]string{numberKey: "34"}
	start := env.Now()
	env.ExecuteWorkflow(workflow.PR, intake)

	require.NoError(t, env.GetWorkflowError())

	var got contracts.PREnd

	require.NoError(t, env.GetWorkflowResult(&got))
	require.Equal(t, contracts.PRAbandoned, got.Outcome)
	require.Equal(t, 2*poll, env.Now().Sub(start))
}

func TestPRPollCadenceWithQueuedSignals(t *testing.T) {
	t.Parallel()

	var suite testsuite.WorkflowTestSuite

	env := suite.NewTestWorkflowEnvironment()
	reader := new(workflow.GitHubReader)
	env.RegisterActivity(reader.ReadPR)
	env.RegisterWorkflow(workflow.PR)

	const deliveries = 16

	pullRequest := contracts.PRID{Repository: repository, Number: 34}
	open := workflow.PRSnapshot{HeadSHA: "current", Closed: false, Merged: false}
	closed := workflow.PRSnapshot{HeadSHA: "final", Closed: true, Merged: false}
	delay := 59 * time.Second
	burst := 15*time.Minute - 5*time.Second

	env.OnActivity(reader.ReadPR, mock.Anything, pullRequest).Return(open, nil).Once()
	env.OnActivity(reader.ReadPR, mock.Anything, pullRequest).After(delay).Return(open, nil).Times(deliveries + 1)
	env.OnActivity(reader.ReadPR, mock.Anything, pullRequest).Return(closed, nil).Once()

	wake := contracts.PRClosure{PR: pullRequest, Delivery: "duplicate", HeadSHA: "previous", Merged: true}

	env.RegisterDelayedCallback(func() {
		for range deliveries {
			env.SignalWorkflow(contracts.PRClosed, wake)
		}
	}, burst)

	var intake contracts.PRIntake

	intake.Repository = repository
	intake.Fields = map[string]string{numberKey: "34"}
	start := env.Now()
	env.ExecuteWorkflow(workflow.PR, intake)

	require.NoError(t, env.GetWorkflowError())
	env.AssertExpectations(t)
	// Both scheduled polls run before the 45-minute tick, even with all 16 signal reads queued.
	require.Equal(t, burst+(deliveries+1)*delay, env.Now().Sub(start))
}

type eventSink struct {
	names []string
	modes []any
}

func (*eventSink) Debug(string, ...any) {}
func (*eventSink) Warn(string, ...any)  {}
func (*eventSink) Error(string, ...any) {}

func (s *eventSink) Info(message string, fields ...any) {
	if message != "pr_decided" && message != "pr_ended" {
		return
	}

	s.names = append(s.names, message)

	for index := 0; index < len(fields); index += 2 {
		if fields[index] == "mode" {
			s.modes = append(s.modes, fields[index+1])
		}
	}
}

type fixtureTransport struct {
	responses []string
	requests  []string
}

func (f *fixtureTransport) RoundTrip(req *http.Request) (*http.Response, error) {
	index := min(len(f.requests), len(f.responses)-1)
	f.requests = append(f.requests, req.Method+" "+req.URL.String())

	response := new(http.Response)
	response.StatusCode = http.StatusOK

	if f.responses[index] == "" {
		response.StatusCode = http.StatusBadGateway
	}

	response.Body = io.NopCloser(strings.NewReader(f.responses[index]))

	return response, nil
}
