// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package machine

import "testing"

func TestTransitionTableTotal(t *testing.T) {
	t.Parallel()

	states := []State{Gate, Review, Fix, Merge, Merged, Closed, Exhausted, Timeout}
	events := []EventKind{
		GateChecked, HeadPushed, ReviewStarted, ReviewGo, ReviewBlock,
		MergeSucceeded, MergeRefused, PRClosed, DeadlineReached,
	}

	err := transitionTable(0).CheckTotal(states, events)
	if err != nil {
		t.Fatal(err)
	}
}
