// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package route

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"strings"
	"testing"
	"time"
)

const (
	github   = "github"
	pullReq  = "pull_request"
	maxInput = 8 << 10
)

var errDenied = errors.New("denied")

type fakeTemporal struct {
	err   error
	calls []Call
}

func (f *fakeTemporal) Do(_ context.Context, call Call) error {
	f.calls = append(f.calls, call)

	return f.err
}

type fakeParks map[string]string

func (f fakeParks) Parked(_ context.Context, seq uint64, rule string) (bool, error) {
	_, found := f[fmt.Sprintf("%d.%s", seq, rule)]

	return found, nil
}

func (f fakeParks) Park(_ context.Context, seq uint64, rule, reason string) error {
	f[fmt.Sprintf("%d.%s", seq, rule)] = reason

	return nil
}

func event(provider, name, payload string) Event {
	return Event{
		Provider: provider, Name: name, Delivery: "d1", Repository: "tbhb-dev/tbhbdev", ReceivedAt: "now",
		Payload: []byte(payload), Seq: 7,
	}
}

func prEvent() Event {
	return event(github, pullReq, `{"action":"synchronize","number":12,"sender":{"login":"octo"}}`)
}

func prRule() Rule {
	return Rule{
		Name: "pr-activity", Provider: github, WorkflowID: "pr/{{.repository}}/{{.number}}",
		WorkflowType: "", Events: []string{pullReq}, Actions: []string{"synchronize"},
		IDFromWorkflowID: false, DropNotFound: true, RejectDuplicate: false, Live: true,
	}
}

func newDispatcher(temporal Temporal, parks Parks, rules ...Rule) *Dispatcher {
	return &Dispatcher{Temporal: temporal, Parks: parks, Log: slog.New(slog.DiscardHandler), Rules: rules, Live: true}
}

func TestAnswerClasses(t *testing.T) {
	t.Parallel()

	transient := fmt.Errorf("%w: down", ErrTransient)
	cases := []struct {
		edit   func(*Rule)
		err    error
		name   string
		acked  bool
		parked bool
	}{
		{nil, nil, "success", true, false},
		{nil, ErrNotFound, "not found dropped", true, false},
		{func(r *Rule) { r.DropNotFound = false }, ErrNotFound, "not found kept", true, true},
		{func(r *Rule) { r.RejectDuplicate = true }, ErrAlreadyStarted, "already started", true, false},
		{nil, errDenied, "unlisted answer", true, true},
		{nil, transient, "transient", false, false},
		{func(r *Rule) { r.WorkflowID = "{{.nope}}" }, nil, "template error", true, true},
		{func(r *Rule) { r.WorkflowID, r.IDFromWorkflowID = "", true }, nil, "empty workflowid", true, true},
		{func(r *Rule) { r.Live = false }, nil, "rule not live", true, false},
		{func(r *Rule) { r.Actions = []string{"closed"} }, nil, "other action", true, false},
	}

	for _, test := range cases {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			rule := prRule()
			if test.edit != nil {
				test.edit(&rule)
			}

			parks := fakeParks{}
			decision := newDispatcher(
				&fakeTemporal{err: test.err, calls: nil},
				parks,
				rule,
			).Handle(t.Context(), prEvent(), 1)

			if decision.Ack != test.acked || (len(parks) == 1) != test.parked {
				t.Fatalf("ack = %v, parks = %v; want ack %v, parked %v", decision.Ack, parks, test.acked, test.parked)
			}

			if !decision.Ack && decision.Delay != time.Second {
				t.Fatalf("delay = %v, want 1s", decision.Delay)
			}
		})
	}
}

func TestRedeliverySkipsParkedRuleAndOffStartsNothing(t *testing.T) {
	t.Parallel()

	bad := prRule()
	bad.Name, bad.WorkflowID = "bad", "{{.nope}}"
	parks := fakeParks{}
	temporal := &fakeTemporal{err: fmt.Errorf("%w: down", ErrTransient), calls: nil}
	dispatcher := newDispatcher(temporal, parks, bad, prRule())

	if dispatcher.Handle(t.Context(), prEvent(), 1).Ack || len(parks) != 1 {
		t.Fatalf("first delivery: parks = %v, want the bad rule parked and the event pending", parks)
	}

	temporal.err, temporal.calls = nil, nil
	if !dispatcher.Handle(t.Context(), prEvent(), 2).Ack || len(temporal.calls) != 1 {
		t.Fatalf("redelivery: calls = %d, want only the good rule", len(temporal.calls))
	}

	// In off mode the event is acknowledged and nothing is called.
	temporal.calls, dispatcher.Live = nil, false
	if got := dispatcher.Handle(t.Context(), prEvent(), 3); !got.Ack || len(temporal.calls) != 0 {
		t.Fatalf("off mode: ack = %v, calls = %d", got.Ack, len(temporal.calls))
	}
}

func TestProjectedPullRequestKeepsItsNumber(t *testing.T) {
	t.Parallel()

	payload := `{"truncated":true,"action":"synchronize","pull_request":{"number":34},"sender":{"login":"octo"}}`
	temporal := &fakeTemporal{err: nil, calls: nil}
	newDispatcher(temporal, fakeParks{}, prRule()).Handle(t.Context(), event(github, pullReq, payload), 1)

	if len(temporal.calls) != 1 || temporal.calls[0].WorkflowID != "pr/tbhb-dev/tbhbdev/34" {
		t.Fatalf("calls = %v, want one call with workflow ID pr/tbhb-dev/tbhbdev/34", temporal.calls)
	}
}

func TestBackoffCapsAtFiveMinutes(t *testing.T) {
	t.Parallel()

	want := map[int]time.Duration{1: time.Second, 2: 2 * time.Second, 10: 5 * time.Minute, 500: 5 * time.Minute}
	for attempt, delay := range want {
		if got := Backoff(attempt); got != delay {
			t.Errorf("Backoff(%d) = %v, want %v", attempt, got, delay)
		}
	}
}

func TestInputStaysSmallAndWithoutPayload(t *testing.T) {
	t.Parallel()

	login := strings.Repeat("x", 5000)
	payload := `{"action":"synchronize","number":12,"ref":"refs/heads/main","sender":{"login":"` + login + `"}}`
	temporal := &fakeTemporal{err: nil, calls: nil}
	newDispatcher(temporal, fakeParks{}, prRule()).Handle(t.Context(), event(github, pullReq, payload), 1)

	input := temporal.calls[0].Input

	data, err := json.Marshal(input)
	if err != nil {
		t.Fatal(err)
	}

	if len(data) > maxInput || strings.Contains(string(data), "xxxx") {
		t.Fatalf("input is %d bytes and holds the oversize value", len(data))
	}

	if len(input.FieldsDropped) != 1 || input.FieldsDropped[0] != "sender" || input.Fields["branch"] != "main" {
		t.Fatalf("fields = %v, dropped = %v", input.Fields, input.FieldsDropped)
	}
}
