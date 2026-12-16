// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package machine

import "testing"

func TestTransitionTableTotal(t *testing.T) {
	t.Parallel()

	states := []State{
		Receive, ReadIssue, Waiting, CheckReadyGate, SetReady,
		StartBuild, Reserve, Reserved, Denied, Closed,
	}
	events := []EventKind{
		TriggerReceived, IssueClosed, IssueWaiting, IssueReady,
		ReadyGateChecked, SetReadyAllowed, SetReadyDenied,
		StartBuildAllowed, StartBuildDenied, ReserveSucceeded,
		BlockerChanged, RevisionChanged,
	}

	err := transitionTable().CheckTotal(states, events)
	if err != nil {
		t.Fatal(err)
	}
}
