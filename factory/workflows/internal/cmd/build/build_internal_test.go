// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package build

import (
	"context"
	"testing"

	"github.com/stretchr/testify/require"
	"go.temporal.io/sdk/activity"
	"go.temporal.io/sdk/testsuite"
)

func TestBuildUsesIssueNumberAndReturnsPublication(t *testing.T) {
	t.Parallel()

	var suite testsuite.WorkflowTestSuite

	const branch = "agent/build"

	env := suite.NewTestWorkflowEnvironment()

	var registration activity.RegisterOptions

	registration.Name = "run-issue"
	env.RegisterActivityWithOptions(func(_ context.Context, issue int) (map[string]string, error) {
		if issue != 17 {
			t.Errorf("issue = %d, want 17", issue)
		}

		return map[string]string{"Branch": branch}, nil
	}, registration)
	env.ExecuteWorkflow(Build, issueEvent{
		Repository: "tbhb-dev/factory-workflows-poc",
		Fields:     map[string]string{"number": "17"},
	})
	require.NoError(t, env.GetWorkflowError())

	var got map[string]any

	require.NoError(t, env.GetWorkflowResult(&got))
	require.Equal(t, branch, got["Branch"])
}
