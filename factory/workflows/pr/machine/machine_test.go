// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package machine_test

import (
	"testing"
	"time"

	"go.tbhb.dev/tbhbdev/factory/workflows/pr/machine"
)

const firstRun = "one"

func TestGate(t *testing.T) {
	t.Parallel()

	var unchecked machine.GateStatus

	cases := []struct {
		name string
		head string
		want machine.State
		gate machine.GateStatus
	}{
		{"draft", "a", machine.Gate, machine.GateStatus{Draft: true, Oversize: false, ChecksPassed: true}},
		{"oversize", "a", machine.Gate, machine.GateStatus{Draft: false, Oversize: true, ChecksPassed: true}},
		{"failed or pending", "a", machine.Gate, unchecked},
		{"check for old head", "old", machine.Gate, passingGate("a").Gate},
		{"ready", "a", machine.Review, passingGate("a").Gate},
	}
	for _, scenario := range cases {
		t.Run(scenario.name, func(t *testing.T) {
			t.Parallel()

			deadline := time.Unix(100, 0)
			got, err := machine.New("a", deadline).Step(
				deadline.Add(-time.Second),
				machine.Event{Kind: machine.GateChecked, Head: scenario.head, RunID: "", Gate: scenario.gate},
			)

			if err != nil || got.State != scenario.want {
				t.Fatalf("gate check: got %v, %v, want %s", got, err, scenario.want)
			}
		})
	}
}

func TestLifecycle(t *testing.T) {
	t.Parallel()

	type step struct {
		state machine.State
		runID string
		event machine.Event
	}

	cases := []struct {
		name   string
		steps  []step
		blocks int
	}{
		{"requires a judgment for the active run and head", []step{
			{machine.Gate, "", event(machine.ReviewGo, "a", firstRun)},
			{machine.Review, "", passingGate("a")},
			{machine.Review, "", event(machine.ReviewGo, "a", firstRun)},
			{machine.Review, firstRun, event(machine.ReviewStarted, "a", firstRun)},
			{machine.Review, firstRun, event(machine.ReviewStarted, "a", "other")},
			{machine.Review, firstRun, event(machine.ReviewGo, "a", "other")},
			{machine.Review, firstRun, event(machine.ReviewBlock, "old", firstRun)},
			{machine.Merge, firstRun, event(machine.ReviewGo, "a", firstRun)},
			{machine.Merge, firstRun, event(machine.MergeSucceeded, "a", "other")},
			{machine.Merged, "", event(machine.MergeSucceeded, "a", firstRun)},
			{machine.Merged, "", event(machine.HeadPushed, "b", "")},
		}, 0},
		{"push invalidates a go judgment", []step{
			{machine.Review, "", passingGate("a")},
			{machine.Review, firstRun, event(machine.ReviewStarted, "a", firstRun)},
			{machine.Merge, firstRun, event(machine.ReviewGo, "a", firstRun)},
			{machine.Merge, firstRun, event(machine.HeadPushed, "a", "")},
			{machine.Gate, "", event(machine.HeadPushed, "b", "")},
			{machine.Gate, "", event(machine.MergeSucceeded, "a", firstRun)},
			{machine.Gate, "", passingGate("a")},
			{machine.Gate, "", event(machine.ReviewGo, "a", firstRun)},
			{machine.Closed, "", event(machine.PRClosed, "", "")},
		}, 0},
		{"third block exhausts the PR across heads", []step{
			{machine.Review, "", passingGate("a")},
			{machine.Review, firstRun, event(machine.ReviewStarted, "a", firstRun)},
			{machine.Fix, "", event(machine.ReviewBlock, "a", firstRun)},
			{machine.Fix, "", event(machine.ReviewBlock, "a", firstRun)},
			{machine.Gate, "", event(machine.HeadPushed, "b", "")},
			{machine.Review, "", passingGate("b")},
			{machine.Review, "two", event(machine.ReviewStarted, "b", "two")},
			{machine.Fix, "", event(machine.ReviewBlock, "b", "two")},
			{machine.Gate, "", event(machine.HeadPushed, "c", "")},
			{machine.Review, "", passingGate("c")},
			{machine.Review, "three", event(machine.ReviewStarted, "c", "three")},
			{machine.Exhausted, "", event(machine.ReviewBlock, "c", "three")},
			{machine.Exhausted, "", event(machine.HeadPushed, "d", "")},
		}, 3},
	}
	for _, scenario := range cases {
		t.Run(scenario.name, func(t *testing.T) {
			t.Parallel()

			deadline := time.Unix(100, 0)
			got := machine.New("a", deadline)

			for _, step := range scenario.steps {
				next, err := got.Step(deadline.Add(-time.Second), step.event)
				if err != nil || next.State != step.state || next.RunID != step.runID {
					t.Fatalf("%s from %s: got %v, %v, want %s with run %q",
						step.event.Kind, got.State, next, err, step.state, step.runID)
				}

				got = next
			}

			if got.Blocks != scenario.blocks {
				t.Fatalf("blocks: got %d, want %d", got.Blocks, scenario.blocks)
			}
		})
	}
}

func TestRefusalAndDeadline(t *testing.T) {
	t.Parallel()

	deadline := time.Unix(100, 0)
	before := deadline.Add(-time.Second)
	cases := []struct {
		now   time.Time
		want  machine.State
		runID string
		event machine.Event
	}{
		{before, machine.Gate, "", event(machine.DeadlineReached, "", "")},
		{before, machine.Review, "", passingGate("a")},
		{before, machine.Review, firstRun, event(machine.ReviewStarted, "a", firstRun)},
		{before, machine.Merge, firstRun, event(machine.ReviewGo, "a", firstRun)},
		{before, machine.Merge, firstRun, event(machine.MergeRefused, "a", "other")},
		{before, machine.Gate, "", event(machine.MergeRefused, "a", firstRun)},
		{before, machine.Gate, "", event(machine.MergeSucceeded, "a", firstRun)},
		{before, machine.Review, "", passingGate("a")},
		{before, machine.Review, "", event(machine.ReviewStarted, "a", firstRun)},
		{before, machine.Review, "", event(machine.ReviewGo, "a", firstRun)},
		{before, machine.Review, "two", event(machine.ReviewStarted, "a", "two")},
		{deadline, machine.Timeout, "", event(machine.ReviewGo, "a", "two")},
		{deadline, machine.Timeout, "", event(machine.HeadPushed, "b", "")},
	}

	got := machine.New("a", deadline)
	for _, scenario := range cases {
		next, err := got.Step(scenario.now, scenario.event)
		if err != nil || next.State != scenario.want || next.RunID != scenario.runID || !next.Deadline.Equal(deadline) {
			t.Fatalf("%s: got %v, %v, want %s with run %q and deadline %s",
				scenario.event.Kind, next, err, scenario.want, scenario.runID, deadline)
		}

		got = next
	}
}

func event(kind machine.EventKind, head, runID string) machine.Event {
	var gate machine.GateStatus

	return machine.Event{Kind: kind, Head: head, RunID: runID, Gate: gate}
}

func passingGate(head string) machine.Event {
	return machine.Event{
		Kind:  machine.GateChecked,
		Head:  head,
		RunID: "",
		Gate:  machine.GateStatus{Draft: false, Oversize: false, ChecksPassed: true},
	}
}
