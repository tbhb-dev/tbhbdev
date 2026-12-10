// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"bytes"
	"testing"

	"github.com/stretchr/testify/require"

	enumspb "go.temporal.io/api/enums/v1"
	sdk "go.temporal.io/sdk/client"
)

func TestScheduleApplyUpsertsAndNamesRemovedHosts(t *testing.T) {
	t.Parallel()

	server := devServer(t)
	apply := func(hosts string) string {
		var stdout bytes.Buffer

		args := []string{scheduleCommand, applyCommand, "--hosts", hosts, addressFlag, server.FrontendHostPort()}
		require.Equal(t, exitOK, Run(t.Context(), args, &stdout, t.Output()))

		return stdout.String()
	}

	require.Empty(t, apply("a,b"))
	require.Equal(t, "removed b\n", apply("a"))

	desc, err := server.Client().ScheduleClient().GetHandle(t.Context(), scheduleID).Describe(t.Context())
	require.NoError(t, err)

	action, isStart := desc.Schedule.Action.(*sdk.ScheduleWorkflowAction)
	require.True(t, isStart)
	require.Equal(t, sweepName, action.Workflow)
	require.Equal(t, sweepRunTimeout, action.WorkflowRunTimeout)
	require.Equal(t, taskQueue, action.TaskQueue)
	require.Equal(t, enumspb.SCHEDULE_OVERLAP_POLICY_SKIP, desc.Schedule.Policy.Overlap)
	require.Len(t, desc.Schedule.Spec.Intervals, 1)
	require.Equal(t, sweepInterval, desc.Schedule.Spec.Intervals[0].Every)
}
