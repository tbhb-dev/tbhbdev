// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package machine_test

import (
	"slices"
	"testing"

	"github.com/cedar-policy/cedar-go"
	"github.com/cedar-policy/cedar-go/x/exp/ast"
	"github.com/cedar-policy/cedar-go/x/exp/schema"
	"github.com/cedar-policy/cedar-go/x/exp/schema/validate"

	"go.tbhb.dev/tbhbdev/factory/workflows/issue/machine"
)

const (
	trig1, trig2, rev1, rev2, routeA, routeB = "t1", "t2", "rev-1", "rev-2", "route-a", "route-b"
	actSetReady, actStartBuild               = "SetReady", "StartBuild"
)

const issueSchemaDoc = `entity Trigger; entity Issue; action SetReady, StartBuild appliesTo {
	principal: Trigger, resource: Issue, context: { ready_gate_ok: Bool, superseded: Bool, proof_valid: Bool } };`

const issuePolicyDoc = `forbid(principal, action in [Action::"SetReady", Action::"StartBuild"], resource)
when { !context.ready_gate_ok || context.superseded || !context.proof_valid };
permit(principal, action in [Action::"SetReady", Action::"StartBuild"], resource)
when { context.ready_gate_ok && !context.superseded && context.proof_valid };`

type fixture struct {
	policies     *cedar.PolicySet
	reservations []string
	snapshot     machine.Snapshot
	gateOK       bool
}

func newFixture(t *testing.T, gateOK bool) *fixture {
	t.Helper()

	var cedarSchema schema.Schema

	uErr := cedarSchema.UnmarshalCedar([]byte(issueSchemaDoc))
	resolved, rErr := cedarSchema.Resolve()
	policies, pErr := cedar.NewPolicySetFromBytes("issue.cedar", []byte(issuePolicyDoc))

	if uErr != nil || rErr != nil || pErr != nil {
		t.Fatalf("cedar setup: %v, %v, %v", uErr, rErr, pErr)
	}

	validator := validate.New(resolved)
	for id, policy := range policies.All() {
		vErr := validator.Policy(string(id), (*ast.Policy)(policy.AST()))
		if vErr != nil {
			t.Fatal(vErr)
		}
	}

	return &fixture{policies: policies, reservations: nil, snapshot: machine.New(), gateOK: gateOK}
}

func (fix *fixture) run(t *testing.T, events ...machine.Event) {
	t.Helper()

	for _, current := range events {
		before := fix.snapshot.State

		next, err := fix.snapshot.Step(current)
		if err != nil {
			t.Fatalf("%s from %s: %v", current.Kind, fix.snapshot.State, err)
		}

		if before != machine.Reserved && next.State == machine.Reserved {
			fix.reservations = append(fix.reservations, current.Trigger)
		}

		fix.snapshot = next
	}
}

func (fix *fixture) decide(t *testing.T, action, trigger, revision string, apply bool) bool {
	t.Helper()

	decision, diag := cedar.Authorize(fix.policies, nil, cedar.Request{
		Principal: cedar.NewEntityUID("Trigger", cedar.String(trigger)),
		Action:    cedar.NewEntityUID("Action", cedar.String(action)),
		Resource:  cedar.NewEntityUID("Issue", "tbhb-dev/tbhbdev#3233"),
		Context: cedar.NewRecord(cedar.RecordMap{
			"ready_gate_ok": cedar.Boolean(fix.snapshot.Proof.ReadyGateOK),
			"superseded":    cedar.Boolean(trigger != fix.snapshot.Trigger),
			"proof_valid":   cedar.Boolean(fix.snapshot.Proof.Valid && revision == fix.snapshot.Proof.Revision),
		}),
	})
	if len(diag.Errors) > 0 {
		t.Fatalf("cedar %s: %v", action, diag.Errors)
	}

	allowed := decision == cedar.Allow

	if apply {
		kind := map[string][2]machine.EventKind{
			actSetReady:   {machine.SetReadyDenied, machine.SetReadyAllowed},
			actStartBuild: {machine.StartBuildDenied, machine.StartBuildAllowed},
		}[action][map[bool]int{false: 0, true: 1}[allowed]]
		fix.run(t, ev(kind, trigger, revision))
	}

	return allowed
}

func (fix *fixture) admit(t *testing.T, trigger, revision, route string) {
	t.Helper()

	if trigger != fix.snapshot.Trigger {
		fix.run(t, ev(machine.TriggerReceived, trigger, ""))
	}

	fix.run(t, ready(trigger, revision, route), gate(trigger, revision, fix.gateOK))
	fix.decide(t, actSetReady, trigger, revision, true)
	fix.decide(t, actStartBuild, trigger, revision, true)
}

func (fix *fixture) require(t *testing.T, want machine.State, res []string, valid, gateOK bool) {
	t.Helper()

	if fix.snapshot.State != want || !slices.Equal(fix.reservations, res) ||
		fix.snapshot.Proof.Valid != valid || fix.snapshot.Proof.ReadyGateOK != gateOK {
		t.Fatalf("got (%s, %v, %+v), want (%s, %v, valid=%t, gate=%t)",
			fix.snapshot.State, fix.reservations, fix.snapshot.Proof, want, res, valid, gateOK)
	}
}

func ev(kind machine.EventKind, trig, rev string) machine.Event {
	return machine.Event{Kind: kind, Trigger: trig, Revision: rev, Route: "", ReadyGateOK: false}
}

func ready(trig, rev, route string) machine.Event {
	return machine.Event{Kind: machine.IssueReady, Trigger: trig, Revision: rev, Route: route, ReadyGateOK: false}
}

func gate(trig, rev string, passed bool) machine.Event {
	return machine.Event{Kind: machine.ReadyGateChecked, Trigger: trig, Revision: rev, Route: "", ReadyGateOK: passed}
}

func TestReceiveAndReadIssue(t *testing.T) {
	t.Parallel()

	for _, scenario := range []struct {
		name      string
		wantState machine.State
		events    []machine.Event
		wantProof bool
	}{
		{"closed", machine.Closed, []machine.Event{
			ev(machine.IssueClosed, trig1, ""), ev(machine.TriggerReceived, "", ""),
			ev(machine.TriggerReceived, trig1, ""), ev(machine.IssueClosed, "other", ""),
			ev(machine.IssueClosed, trig1, ""), ev(machine.TriggerReceived, trig2, ""),
		}, false},
		{"waiting", machine.Waiting, []machine.Event{
			ev(machine.TriggerReceived, trig1, ""), ev(machine.IssueWaiting, "other", rev1),
			ev(machine.IssueWaiting, trig1, rev1), ready(trig1, rev1, routeA),
		}, false},
		{"ready", machine.CheckReadyGate, []machine.Event{
			ev(machine.TriggerReceived, trig1, ""), ready(trig1, "", routeA),
			ready(trig1, rev1, ""), ready("other", rev1, routeA), ready(trig1, rev1, routeA),
		}, true},
	} {
		fix := newFixture(t, true)
		fix.run(t, scenario.events...)
		fix.require(t, scenario.wantState, nil, scenario.wantProof, false)

		if scenario.wantProof && fix.snapshot.Proof.Route != routeA {
			t.Fatalf("%s route=%q, want %q", scenario.name, fix.snapshot.Proof.Route, routeA)
		}
	}
}

func TestFirstReadyFreezeAndEvidenceInvalidation(t *testing.T) {
	t.Parallel()

	fix := newFixture(t, true)
	fix.run(t, ev(machine.TriggerReceived, trig1, ""), ready(trig1, rev1, routeA), ready(trig1, rev1, routeB),
		ev(machine.RevisionChanged, "", rev2), ready(trig1, rev2, routeB))

	if fix.snapshot.FirstReady != (machine.ReadyRead{Revision: rev1, Route: routeA}) ||
		fix.snapshot.Proof.Route != routeA || fix.snapshot.Proof.Revision != rev2 {
		t.Fatalf("freeze failed: %+v %+v", fix.snapshot.FirstReady, fix.snapshot.Proof)
	}

	fix.run(t, gate(trig1, rev2, true), ev(machine.BlockerChanged, "", ""), ev(machine.SetReadyAllowed, trig1, rev2),
		ev(machine.ReserveSucceeded, trig1, rev2), ready(trig1, rev2, routeB))
	fix.require(t, machine.CheckReadyGate, nil, true, false)

	fix.run(t, gate(trig1, rev2, true))
	fix.decide(t, actSetReady, trig1, rev2, true)
	fix.decide(t, actStartBuild, trig1, rev2, true)
	fix.run(t, ev(machine.RevisionChanged, "", rev2), ev(machine.RevisionChanged, "", "rev-3"),
		ev(machine.ReserveSucceeded, trig1, rev2), ready(trig1, rev2, routeB))
	fix.require(t, machine.ReadIssue, nil, false, false)

	fix.admit(t, trig1, "rev-3", routeB)
	fix.run(t, ev(machine.ReserveSucceeded, trig1, "rev-3"))
	fix.require(t, machine.Reserved, []string{trig1}, true, true)
}

func TestCheckReadyGateAndTriggerReservation(t *testing.T) {
	t.Parallel()

	fix := newFixture(t, true)
	fix.admit(t, trig1, rev1, routeA)
	fix.run(t, ev(machine.ReserveSucceeded, trig1, rev1))
	fix.require(t, machine.Reserved, []string{trig1}, true, true)

	fix = newFixture(t, false)
	fix.run(t, ev(machine.TriggerReceived, trig1, ""), ready(trig1, rev1, routeA), gate(trig1, rev1, false))

	if fix.decide(t, actSetReady, trig1, rev1, true) || fix.decide(t, actStartBuild, trig1, rev1, false) {
		t.Fatal("Cedar allowed action despite failing gate")
	}

	fix.run(t, ev(machine.ReserveSucceeded, trig1, rev1), ev(machine.TriggerReceived, trig1, ""),
		ev(machine.ReserveSucceeded, trig1, rev1))
	fix.require(t, machine.Denied, nil, false, false)
	fix.gateOK = true
	fix.admit(t, trig2, rev1, routeB)
	fix.run(t, ev(machine.ReserveSucceeded, trig2, rev1))
	fix.require(t, machine.Reserved, []string{trig2}, true, true)

	fix = newFixture(t, true)
	fix.admit(t, trig1, rev1, routeA)
	fix.run(t, ev(machine.TriggerReceived, trig2, ""), ev(machine.ReserveSucceeded, trig1, rev1),
		ready(trig2, rev1, routeB), gate(trig2, rev1, true))

	if fix.decide(t, actStartBuild, trig1, rev1, false) {
		t.Fatal("StartBuild allowed superseded trigger")
	}

	fix.decide(t, actSetReady, trig2, rev1, true)
	fix.run(t, ev(machine.StartBuildDenied, trig2, rev1), ev(machine.ReserveSucceeded, trig1, rev1),
		ev(machine.ReserveSucceeded, trig2, rev1))
	fix.require(t, machine.Denied, nil, false, false)
}
