// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package route

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"os"
	"strconv"
	"strings"
	"testing"
	"time"
)

const (
	github   = "github"
	pullReq  = "pull_request"
	maxInput = 8 << 10

	planWorkflowID  = "plan/I_plan99"
	planEventSignal = "plan_event"
	planOpenSignal  = "plan_opened"
	prOpenRule      = "pr-open"
	prOpenSignal    = "pr_opened"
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
	return f[fmt.Sprintf("%d.%s", seq, rule)] != "", nil
}

func (f fakeParks) Park(_ context.Context, seq uint64, rule, reason string) error {
	f[fmt.Sprintf("%d.%s", seq, rule)] = reason

	return nil
}

func event(name, payload string) Event {
	return Event{
		Provider: github, Name: name, Delivery: "d1", Repository: "tbhb-dev/tbhbdev", ReceivedAt: "now",
		Payload: []byte(payload), Seq: 7,
	}
}

func prEvent() Event {
	return event(pullReq, `{"action":"synchronize","number":12,"sender":{"login":"octo"}}`)
}

func prRule() Rule {
	return Rule{
		Name: "pr-activity", Provider: github, WorkflowID: "pr/{{.repository}}/{{.number}}",
		WorkflowType: "", Signal: "", IssueType: "", ExcludeAction: "",
		Events: []string{pullReq}, Actions: []string{"synchronize"},
		IDFromWorkflowID: false, DropNotFound: true, RejectDuplicate: false,
		EmptyBuildKey: false, Live: true,
	}
}

func newDispatcher(temporal Temporal, parks Parks, rules ...Rule) *Dispatcher {
	return &Dispatcher{
		Temporal: temporal, Parks: parks, Log: slog.New(slog.DiscardHandler),
		Rules: rules, Live: true, PlanEvents: true,
	}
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
	newDispatcher(temporal, fakeParks{}, prRule()).Handle(t.Context(), event(pullReq, payload), 1)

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

	payload := `{"action":"synchronize","ref":"refs/heads/main","sender":{"login":"` + strings.Repeat("x", 5000) + `"}}`
	temporal := &fakeTemporal{err: nil, calls: nil}
	newDispatcher(temporal, fakeParks{}, prRule()).Handle(t.Context(), event(pullReq, payload), 1)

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

func TestGitHubStartInputBudgetCountsJSONEscaping(t *testing.T) {
	t.Parallel()

	escaped := strings.Repeat("&", 800)
	fixture := startFixture{
		name: "standalone pull_request with escaped fields", eventName: pullReq,
		payload: prPayload(31, escaped, fmt.Sprintf(`"correlationid":%q,`, escaped)),
		wantID:  "pr/tbhb-dev/tbhbdev/31", wantType: "PR", wantSignal: prOpenSignal,
		wantRule: prOpenRule, wantNumber: "31", wantNodeID: "", wantIssueTyp: "", wantBranch: escaped,
	}

	assertStartFixture(t, fixture)
}

func TestOversizeInputMetadataParksRule(t *testing.T) {
	t.Parallel()

	delivery := event(issuesEvent, issuePayload(openedAction, "", "I_ord42", 42))
	delivery.Delivery = strings.Repeat("x", maxInput)
	temporal := &fakeTemporal{err: nil, calls: nil}
	parks := fakeParks{}
	decision := newDispatcher(temporal, parks, liveGitHubRules()...).Handle(t.Context(), delivery, 1)

	if !decision.Ack || len(temporal.calls) != 0 || parks["7.issue-open"] == "" {
		t.Fatalf("oversize metadata: ack = %v, calls = %d, parks = %v", decision.Ack, len(temporal.calls), parks)
	}
}

const bodySentinel = "SECRET_SENTINEL_PAYLOAD_BODY"

type startFixture struct {
	name         string
	eventName    string
	payload      string
	wantID       string
	wantType     string
	wantSignal   string
	wantRule     string
	wantNumber   string
	wantNodeID   string
	wantIssueTyp string
	wantBranch   string
}

func liveGitHubRules() []Rule {
	rules := GitHubRules()
	for i := range rules {
		rules[i].Live = true
	}

	return rules
}

func issuePayload(action, issueType, nodeID string, number int) string {
	typeJSON := "null"
	if issueType != "" {
		typeJSON = fmt.Sprintf(`{"name":%q}`, issueType)
	}

	nodeJSON := ""
	if nodeID != "" {
		nodeJSON = fmt.Sprintf(`"node_id":%q,`, nodeID)
	}

	bigBody := bodySentinel + strings.Repeat("a", 10<<10)

	return fmt.Sprintf(
		`{"action":%q,"issue":{"number":%d,%s"type":%s,"body":%q},`+
			`"repository":{"full_name":"tbhb-dev/tbhbdev"},"sender":{"login":"octo"}}`,
		action,
		number,
		nodeJSON,
		typeJSON,
		bigBody,
	)
}

func prPayload(number int, branch, extra string) string {
	bigBody := bodySentinel + strings.Repeat("b", 10<<10)

	return fmt.Sprintf(
		`{"action":"opened","number":%d,%s"pull_request":{"number":%d,`+
			`"head":{"ref":%q,"sha":"deadbeef"},"body":%q},`+
			`"repository":{"full_name":"tbhb-dev/tbhbdev"},"sender":{"login":"octo"}}`,
		number,
		extra,
		number,
		branch,
		bigBody,
	)
}

func assertSmallInputWithoutBody(t *testing.T, input Input) {
	t.Helper()

	data, err := json.Marshal(input)
	if err != nil {
		t.Fatal(err)
	}

	if len(data) >= maxInput || strings.Contains(string(data), bodySentinel) {
		t.Fatalf("input is %d bytes or contains body sentinel", len(data))
	}
}

func assertStartFixture(t *testing.T, fixture startFixture) {
	t.Helper()

	temporal := &fakeTemporal{err: nil, calls: nil}
	delivery := Event{
		Provider: github, Name: fixture.eventName, Delivery: "d-start",
		Repository: "", ReceivedAt: "2026-12-13T00:00:00Z",
		Payload: []byte(fixture.payload), Seq: 11,
	}

	decision := newDispatcher(temporal, fakeParks{}, liveGitHubRules()...).Handle(t.Context(), delivery, 1)
	if !decision.Ack || len(temporal.calls) != 1 {
		t.Fatalf("ack = %v, calls = %+v; want 1 call", decision.Ack, temporal.calls)
	}

	call := temporal.calls[0]
	if call.WorkflowID != fixture.wantID || call.WorkflowType != fixture.wantType ||
		call.Signal != fixture.wantSignal {
		t.Fatalf("got (%q, %q, %q), want (%q, %q, %q)",
			call.WorkflowID, call.WorkflowType, call.Signal, fixture.wantID, fixture.wantType, fixture.wantSignal)
	}

	input := call.Input
	if input.Delivery != "d-start" || input.Rule != fixture.wantRule || input.Seq != 11 ||
		input.Repository != "tbhb-dev/tbhbdev" {
		t.Fatalf("unexpected input metadata: %+v", input)
	}

	if input.Fields["number"] != fixture.wantNumber || input.Fields["issue_node_id"] != fixture.wantNodeID ||
		input.Fields["issue_type"] != fixture.wantIssueTyp || input.Fields["branch"] != fixture.wantBranch ||
		input.Fields["build_key"] != "" {
		t.Fatalf("unexpected routing fields: %+v", input.Fields)
	}

	assertSmallInputWithoutBody(t, input)
}

func prOpenStartFixture(name string, number int, branch string) startFixture {
	numText := strconv.Itoa(number)

	return startFixture{
		name: name, eventName: pullReq,
		payload: prPayload(number, branch, ""),
		wantID:  "pr/tbhb-dev/tbhbdev/" + numText, wantType: "PR", wantSignal: prOpenSignal,
		wantRule: prOpenRule, wantNumber: numText, wantNodeID: "", wantIssueTyp: "",
		wantBranch: branch,
	}
}

func TestGitHubStartFixtures(t *testing.T) {
	t.Parallel()

	cases := []startFixture{
		{
			name: "issue opened", eventName: issuesEvent,
			payload: issuePayload(openedAction, "", "I_ord42", 42),
			wantID:  "issue/tbhb-dev/tbhbdev/42", wantType: "Issue", wantSignal: "issue_opened",
			wantRule: "issue-open", wantNumber: "42", wantNodeID: "I_ord42", wantIssueTyp: "", wantBranch: "",
		},
		prOpenStartFixture("standalone pull_request opened", 31, "renovate/tbhb_rules"),
		prOpenStartFixture("incumbent agent branch pull_request opened", 51, "agent/tbhbdev-gh3000tb-ac49"),
		{
			name: "plan issue opened", eventName: issuesEvent,
			payload: issuePayload(openedAction, planIssueType, "I_plan99", 99),
			wantID:  planWorkflowID, wantType: planIssueType, wantSignal: planOpenSignal,
			wantRule: "plan-open", wantNumber: "99", wantNodeID: "I_plan99",
			wantIssueTyp: planIssueType, wantBranch: "",
		},
	}

	for _, fixture := range cases {
		t.Run(fixture.name, func(t *testing.T) {
			t.Parallel()

			assertStartFixture(t, fixture)
		})
	}
}

func TestBuildOwnedPRAndOrdinaryIssuesDoNotStartPlan(t *testing.T) {
	t.Parallel()

	t.Run("build-owned pull requests do not start PR or Plan", func(t *testing.T) {
		t.Parallel()

		payloads := []string{
			prPayload(51, "agent/build/3000/1", ""),
			prPayload(54, "agent/build/3000/1/part-2", ""),
			prPayload(52, "feature/x", `"build_key":"bk-1",`),
			`{"action":"opened","number":53,"pull_request":{"number":53,` +
				`"build_key":"bk-2","head":{"ref":"feature/y","sha":"abc"}},` +
				`"repository":{"full_name":"tbhb-dev/tbhbdev"}}`,
		}

		for _, payload := range payloads {
			temporal := &fakeTemporal{err: nil, calls: nil}
			newDispatcher(
				temporal,
				fakeParks{},
				liveGitHubRules()...,
			).Handle(t.Context(), event(pullReq, payload), 1)

			if len(temporal.calls) != 0 {
				t.Fatalf("expected 0 calls for build-owned PR, got %+v", temporal.calls)
			}
		}
	})

	t.Run("ordinary issues start Issue and not Plan", func(t *testing.T) {
		t.Parallel()

		for _, issueType := range []string{"", "Task"} {
			temporal := &fakeTemporal{err: nil, calls: nil}
			delivery := event(issuesEvent, issuePayload(openedAction, issueType, "I_task7", 7))
			newDispatcher(temporal, fakeParks{}, liveGitHubRules()...).Handle(t.Context(), delivery, 1)

			if len(temporal.calls) != 1 || temporal.calls[0].WorkflowType != "Issue" {
				t.Fatalf("issue type %q: calls = %+v, want 1 Issue call", issueType, temporal.calls)
			}
		}
	})
}

func TestPlanIssueEventsSignalAndBypassIssueWorkflow(t *testing.T) {
	t.Parallel()

	issueActivity := Rule{
		Name: "issue-activity", Provider: github, WorkflowID: "issue/{{.repository}}/{{.number}}",
		WorkflowType: "", Signal: "issue_event", IssueType: "",
		ExcludeAction: openedAction, Events: []string{issuesEvent, "issue_comment"}, Actions: nil,
		IDFromWorkflowID: false, DropNotFound: true, RejectDuplicate: false, EmptyBuildKey: false, Live: true,
	}
	rules := append(liveGitHubRules(), issueActivity)

	for _, delivery := range []Event{
		event(issuesEvent, issuePayload("edited", planIssueType, "I_plan99", 99)),
		event(issuesEvent, issuePayload("closed", planIssueType, "I_plan99", 99)),
		event("issue_comment", issuePayload("created", planIssueType, "I_plan99", 99)),
	} {
		temporal := &fakeTemporal{err: nil, calls: nil}
		newDispatcher(temporal, fakeParks{}, rules...).Handle(t.Context(), delivery, 1)

		if len(temporal.calls) != 1 {
			t.Fatalf("%s: calls = %+v, want 1 call", delivery.Name, temporal.calls)
		}

		call := temporal.calls[0]
		if call.WorkflowID != planWorkflowID || call.WorkflowType != "" ||
			call.Signal != planEventSignal || call.Input.Rule != "plan-event" {
			t.Fatalf("%s: got %+v, want signal to plan/I_plan99", delivery.Name, call)
		}
	}

	for _, delivery := range []Event{
		event(issuesEvent, issuePayload("edited", "", "I_ord42", 42)),
		event("issue_comment", issuePayload("created", "Task", "I_ord42", 42)),
	} {
		temporal := &fakeTemporal{err: nil, calls: nil}
		newDispatcher(temporal, fakeParks{}, rules...).Handle(t.Context(), delivery, 1)

		if len(temporal.calls) != 1 || temporal.calls[0].WorkflowID != "issue/tbhb-dev/tbhbdev/42" ||
			temporal.calls[0].Input.Rule != "issue-activity" {
			t.Fatalf("%s: got %+v, want 1 issue-activity call", delivery.Name, temporal.calls)
		}
	}

	// Missing issue.node_id on a Plan-type issue fails template rendering and parks.
	parks := fakeParks{}
	temporal := &fakeTemporal{err: nil, calls: nil}
	delivery := event(issuesEvent, issuePayload(openedAction, planIssueType, "", 100))

	decision := newDispatcher(temporal, parks, rules...).Handle(t.Context(), delivery, 1)
	if !decision.Ack || len(temporal.calls) != 0 || len(parks) != 1 {
		t.Fatalf("missing node_id: ack = %v, calls = %+v, parks = %v", decision.Ack, temporal.calls, parks)
	}
}

func TestGitHubRulesKeepPlanFenceClosedByDefault(t *testing.T) {
	t.Parallel()

	rules := GitHubRules()
	if len(rules) != 4 {
		t.Fatalf("len(GitHubRules()) = %d, want 4", len(rules))
	}

	for _, rule := range rules {
		if rule.Live != (rule.IssueType == planIssueType) {
			t.Fatalf("unexpected live state of rule %s: %v", rule.Name, rule.Live)
		}
	}

	temporal := &fakeTemporal{err: nil, calls: nil}
	parks := fakeParks{}
	dispatcher := &Dispatcher{
		Temporal: temporal, Parks: parks, Log: slog.New(slog.DiscardHandler),
		Rules: rules, Live: true, PlanEvents: false,
	}

	for _, delivery := range []Event{
		event(issuesEvent, issuePayload(openedAction, "", "I_1", 1)),
		event(pullReq, prPayload(2, "main", "")),
		event(issuesEvent, issuePayload(openedAction, planIssueType, "I_3", 3)),
		event(issuesEvent, issuePayload("closed", planIssueType, "I_3", 3)),
		event("issue_comment", issuePayload("created", planIssueType, "I_3", 3)),
		event(issuesEvent, issuePayload(openedAction, planIssueType, "", 4)),
	} {
		if !dispatcher.Handle(t.Context(), delivery, 1).Ack {
			t.Fatalf("event %s not acked", delivery.Name)
		}
	}

	if len(temporal.calls) != 0 || len(parks) != 0 {
		t.Fatalf("closed fence: calls = %+v, parks = %v", temporal.calls, parks)
	}
}

func TestPlanReplayWithIssueRouteIdle(t *testing.T) {
	t.Parallel()

	opened := event(issuesEvent, issuePayload(openedAction, planIssueType, "I_plan99", 99))
	closed := event(issuesEvent, issuePayload("closed", planIssueType, "I_plan99", 99))
	comment := event("issue_comment", issuePayload("created", planIssueType, "I_plan99", 99))
	ordinary := event(issuesEvent, issuePayload(openedAction, "Task", "I_task", 42))
	temporal := &fakeTemporal{err: nil, calls: nil}
	parks := fakeParks{}
	dispatcher := newDispatcher(temporal, parks, GitHubRules()...)

	for _, step := range []struct {
		answer          error
		signal          string
		workflowType    string
		event           Event
		rejectDuplicate bool
	}{
		{nil, "", "", ordinary, false},
		{nil, planOpenSignal, planIssueType, opened, true},
		{nil, planEventSignal, "", closed, false},
		{ErrNotFound, planEventSignal, "", comment, false},
		{ErrAlreadyStarted, planOpenSignal, planIssueType, opened, true},
		{ErrNotFound, planEventSignal, "", closed, false},
	} {
		temporal.err, temporal.calls = step.answer, []Call{}

		decision := dispatcher.Handle(t.Context(), step.event, 1)
		if !decision.Ack || decision.Delay != 0 || len(parks) != 0 {
			t.Fatalf("%s with answer %v: decision = %+v, parks = %v", step.event.Name, step.answer, decision, parks)
		}

		if step.signal == "" {
			if len(temporal.calls) != 0 {
				t.Fatalf("idle Issue route called Temporal: %+v", temporal.calls)
			}

			continue
		}

		if len(temporal.calls) != 1 {
			t.Fatalf("calls = %+v, want %s with answer %v", temporal.calls, step.signal, step.answer)
		}

		call := temporal.calls[0]
		if call.WorkflowID != planWorkflowID || call.Signal != step.signal ||
			call.WorkflowType != step.workflowType || call.RejectDuplicate != step.rejectDuplicate {
			t.Fatalf("call = %+v, want %s with answer %v", call, step.signal, step.answer)
		}
	}
}

func TestPlanReceiptsAfterCloseAreDroppedOnce(t *testing.T) {
	t.Parallel()

	temporal := &fakeTemporal{err: nil, calls: nil}
	parks := fakeParks{}
	dispatcher := newDispatcher(temporal, parks, GitHubRules()...)

	// The close reaches the live Plan workflow, which then ends.
	closed := event(issuesEvent, issuePayload("closed", planIssueType, "I_plan99", 99))
	if decision := dispatcher.Handle(t.Context(), closed, 1); !decision.Ack || len(temporal.calls) != 1 {
		t.Fatalf("close: decision = %+v, calls = %+v", decision, temporal.calls)
	}

	// Later receipts find no workflow. Each is recorded once as a signal, dropped without a
	// retry or a park, and never starts a second Plan workflow, as for a closed Issue.
	for _, step := range []struct{ name, action string }{
		{issuesEvent, "closed"}, {issuesEvent, "reopened"}, {"issue_comment", "deleted"},
	} {
		late := event(step.name, issuePayload(step.action, planIssueType, "I_plan99", 99))
		temporal.err, temporal.calls = ErrNotFound, []Call{}

		decision := dispatcher.Handle(t.Context(), late, 1)
		if !decision.Ack || decision.Delay != 0 || len(parks) != 0 {
			t.Fatalf("%s: decision = %+v, parks = %v", late.Name, decision, parks)
		}

		if len(temporal.calls) != 1 {
			t.Fatalf("%s: calls = %+v, want 1 call", late.Name, temporal.calls)
		}

		if !isPlanEventSignal(temporal.calls[0]) {
			t.Fatalf("%s: call = %+v, want one plan_event signal and no start", late.Name, temporal.calls[0])
		}
	}
}

// isPlanEventSignal reports a signal to the Plan workflow that cannot start one.
func isPlanEventSignal(call Call) bool {
	return call.WorkflowID == planWorkflowID && call.Signal == planEventSignal &&
		call.WorkflowType == "" && !call.RejectDuplicate
}

type buildBranchFixture struct {
	Name     string `json:"name"`
	Branch   string `json:"branch"`
	BuildKey string `json:"buildKey"`
	Issue    string `json:"issue"`
	K        int    `json:"k"`
	OK       bool   `json:"ok"`
}

func TestBuildKeySharedFixtures(t *testing.T) {
	t.Parallel()

	raw, err := os.ReadFile("../../../../workflows/internal/ids/testdata/build_branches.json")
	if err != nil {
		t.Fatal(err)
	}

	var fixtures []buildBranchFixture

	err = json.Unmarshal(raw, &fixtures)
	if err != nil {
		t.Fatal(err)
	}

	if len(fixtures) == 0 {
		t.Fatal("shared fixture table is empty")
	}

	hasIncumbent := false

	for _, fixture := range fixtures {
		if fixture.Branch == "agent/tbhbdev-gh3000tb-ac49" && fixture.BuildKey == "" {
			hasIncumbent = true
		}

		t.Run(fixture.Name, func(t *testing.T) {
			t.Parallel()

			assertBuildKeyFixture(t, fixture)
		})
	}

	if !hasIncumbent {
		t.Fatal("shared fixture table missing incumbent branch agent/tbhbdev-gh3000tb-ac49")
	}
}

func assertBuildKeyFixture(t *testing.T, fixture buildBranchFixture) {
	t.Helper()

	payload := prPayload(51, fixture.Branch, "")
	body := decode([]byte(payload))

	if got := buildKey(body, child(body, "pull_request")); got != fixture.BuildKey {
		t.Fatalf("buildKey(%q) = %q, want %q", fixture.Branch, got, fixture.BuildKey)
	}

	temporal := &fakeTemporal{err: nil, calls: nil}
	newDispatcher(temporal, fakeParks{}, liveGitHubRules()...).Handle(t.Context(), event(pullReq, payload), 1)

	if fixture.BuildKey == "" {
		if len(temporal.calls) != 1 || temporal.calls[0].Input.Rule != prOpenRule ||
			temporal.calls[0].Input.Fields["build_key"] != "" {
			t.Fatalf("branch %q: calls = %+v, want 1 pr-open call with empty build_key", fixture.Branch, temporal.calls)
		}

		return
	}

	if len(temporal.calls) != 0 {
		t.Fatalf("branch %q: calls = %+v, want 0 calls from liveGitHubRules", fixture.Branch, temporal.calls)
	}

	rule := prRule()
	rule.Actions = []string{openedAction}
	temporal = &fakeTemporal{err: nil, calls: nil}
	newDispatcher(temporal, fakeParks{}, rule).Handle(t.Context(), event(pullReq, payload), 1)

	if len(temporal.calls) != 1 || temporal.calls[0].Input.Fields["build_key"] != fixture.BuildKey {
		t.Fatalf("branch %q: calls = %+v, want build_key %q", fixture.Branch, temporal.calls, fixture.BuildKey)
	}
}
