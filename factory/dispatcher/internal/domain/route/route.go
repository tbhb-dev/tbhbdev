// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package route applies the routing table to one event and gives each
// matching rule a durable outcome before the event is acknowledged.
package route

import (
	"bytes"
	"cmp"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"maps"
	"slices"
	"strings"
	"text/template"
	"time"
)

const (
	maxInputSize = 8 << 10
	maxField     = 1 << 10
	maxBackoff   = 5 * time.Minute
	doublings    = 9

	numberField      = "number"
	issueNodeIDField = "issue_node_id"
)

var (
	// ErrNotFound is Temporal's answer when the workflow does not exist.
	ErrNotFound = errors.New("workflow not found")
	// ErrAlreadyStarted is Temporal's answer when the workflow ID is in use.
	ErrAlreadyStarted = errors.New("workflow already started")
	// ErrTransient wraps a Temporal answer that is worth retrying.
	ErrTransient = errors.New("temporal unavailable")

	errEmptyID       = errors.New("workflow ID is empty")
	errInputTooLarge = errors.New("workflow input is 8 KiB or larger")
)

// Event is one stored event as the dispatcher reads it.
type Event struct {
	Provider   string
	Name       string
	Delivery   string
	Repository string
	ReceivedAt string
	Payload    []byte
	Seq        uint64
}

// Rule is one entry of the routing table. A rule with a WorkflowType signals
// with start, and one without signals an existing workflow.
//
//nolint:tagliatelle // Preserve the existing routing table's field names.
type Rule struct {
	Name             string
	Provider         string
	WorkflowID       string `yaml:"workflow_id"`
	WorkflowType     string `yaml:"workflow_type"`
	Signal           string
	IssueType        string `yaml:"issue_type"`
	ExcludeAction    string `yaml:"exclude_action"`
	Events           []string
	Actions          []string
	IDFromWorkflowID bool `yaml:"id_from_workflow_id"`
	DropNotFound     bool `yaml:"drop_not_found"`
	RejectDuplicate  bool `yaml:"reject_duplicate"`
	EmptyBuildKey    bool `yaml:"empty_build_key"`
	Live             bool
}

// Input is the workflow input. It never holds the payload.
type Input struct {
	Provider      string
	Event         string
	Delivery      string
	Repository    string
	ReceivedAt    string
	Rule          string
	Fields        map[string]string
	FieldsDropped []string
	Seq           uint64
}

// MarshalJSON encodes the input with the snake_case names workflows read.
func (i Input) MarshalJSON() ([]byte, error) {
	data, err := json.Marshal(map[string]any{
		"seq": i.Seq, "provider": i.Provider, "event": i.Event, "delivery": i.Delivery,
		"repository": i.Repository, "received_at": i.ReceivedAt, "rule": i.Rule,
		"fields": i.Fields, "fields_dropped": i.FieldsDropped,
	})
	if err != nil {
		return nil, fmt.Errorf("encode input: %w", err)
	}

	return data, nil
}

// Call is one request to Temporal.
type Call struct {
	WorkflowID      string
	WorkflowType    string
	Signal          string
	Input           Input
	RejectDuplicate bool
}

// Temporal sends a call and answers with nil, ErrNotFound, ErrAlreadyStarted,
// an error that wraps ErrTransient, or any other error for a permanent answer.
type Temporal interface {
	Do(ctx context.Context, call Call) error
}

// Parks is the durable per-rule record of permanent failures.
type Parks interface {
	Parked(ctx context.Context, seq uint64, rule string) (bool, error)
	Park(ctx context.Context, seq uint64, rule, reason string) error
}

// ParkRecord is one parked outcome as an operator reads it: the event by
// sequence, the rule, and the redacted error.
type ParkRecord struct {
	Rule  string `json:"rule"`
	Error string `json:"error"`
	Seq   uint64 `json:"seq"`
}

// Decision tells the consumer to acknowledge, or to redeliver after Delay.
type Decision struct {
	Ack   bool
	Delay time.Duration
}

// Dispatcher routes events. With Live false no rule calls Temporal.
type Dispatcher struct {
	Temporal Temporal
	Parks    Parks
	Log      *slog.Logger
	Rules    []Rule
	Live     bool
	// PlanEvents permits routing GitHub Plan issues. It defaults to false.
	PlanEvents bool
}

// Backoff returns the redelivery delay for the given delivery count: one
// second, doubling to five minutes.
func Backoff(delivered int) time.Duration {
	return min(time.Second<<min(max(delivered-1, 0), doublings), maxBackoff)
}

// Handle evaluates every matching rule. The event is acknowledged once each
// rule is done or parked, and a pending rule sends the whole event back.
func (d *Dispatcher) Handle(ctx context.Context, event Event, delivered int) Decision {
	body := decode(event.Payload)

	planIssue := event.Provider == githubProvider && issueTypeName(body) == planIssueType
	if planIssue && !d.PlanEvents {
		return Decision{Ack: true, Delay: 0}
	}

	settled := true

	for _, rule := range d.Rules {
		if planIssue && rule.IssueType != planIssueType {
			continue
		}

		if rule.matches(event, body) {
			settled = d.settle(ctx, rule, event, body) && settled
		}
	}

	if !settled {
		return Decision{Ack: false, Delay: Backoff(delivered)}
	}

	return Decision{Ack: true, Delay: 0}
}

// settle reports whether the rule reached done or parked.
func (d *Dispatcher) settle(ctx context.Context, rule Rule, event Event, body map[string]any) bool {
	log := d.Log.With("rule", rule.Name, "seq", event.Seq)

	if !d.Live || !rule.Live {
		log.InfoContext(ctx, "rule is not live, no call made")

		return true
	}

	parked, err := d.Parks.Parked(ctx, event.Seq, rule.Name)
	if err != nil || parked {
		return err == nil
	}

	call, err := rule.call(event, body)
	if errors.Is(err, errInputTooLarge) {
		return d.park(ctx, event, rule, errInputTooLarge.Error())
	}

	if err != nil {
		return d.park(ctx, event, rule, "workflow ID could not be built")
	}

	err = d.Temporal.Do(ctx, call)

	switch {
	case err == nil:
		return true
	case errors.Is(err, ErrNotFound) && rule.DropNotFound, errors.Is(err, ErrAlreadyStarted) && rule.RejectDuplicate:
		log.InfoContext(ctx, "call dropped", "answer", err.Error())

		return true
	case errors.Is(err, ErrTransient):
		log.WarnContext(ctx, "call will be retried", "answer", err.Error())

		return false
	default:
		return d.park(ctx, event, rule, "temporal rejected the call")
	}
}

func (d *Dispatcher) park(ctx context.Context, event Event, rule Rule, reason string) bool {
	err := d.Parks.Park(ctx, event.Seq, rule.Name, reason)
	if err != nil {
		d.Log.WarnContext(ctx, "park record not written", "rule", rule.Name, "seq", event.Seq)
	}

	return err == nil
}

func (r Rule) matches(event Event, body map[string]any) bool {
	if r.Provider != event.Provider {
		return false
	}

	if len(r.Events) > 0 && !slices.Contains(r.Events, event.Name) {
		return false
	}

	return r.matchesPayload(body)
}

func (r Rule) matchesPayload(body map[string]any) bool {
	action := text(body["action"])
	if len(r.Actions) > 0 && !slices.Contains(r.Actions, action) {
		return false
	}

	if r.ExcludeAction != "" && action == r.ExcludeAction {
		return false
	}

	if r.IssueType != "" && issueTypeName(body) != r.IssueType {
		return false
	}

	if r.EmptyBuildKey && buildKey(body, child(body, "pull_request")) != "" {
		return false
	}

	return true
}

func issueTypeName(body map[string]any) string {
	return text(child(child(body, "issue"), "type")["name"])
}

func (r Rule) call(event Event, body map[string]any) (Call, error) {
	repository := cmp.Or(event.Repository, text(child(body, "repository")["full_name"]))
	input := Input{
		Seq: event.Seq, Provider: event.Provider, Event: event.Name, Delivery: event.Delivery,
		Repository: repository, ReceivedAt: event.ReceivedAt, Rule: r.Name,
		Fields: nil, FieldsDropped: nil,
	}

	projectionErr := routingFields(body, &input)
	if projectionErr != nil {
		return Call{}, projectionErr
	}

	workflowID := text(body["workflowid"])

	if !r.IDFromWorkflowID {
		tmpl, err := template.New(r.Name).Option("missingkey=error").Parse(r.WorkflowID)
		if err != nil {
			return Call{}, fmt.Errorf("parse template: %w", err)
		}

		data := map[string]any{
			"repository": repository, numberField: input.Fields[numberField], "data": scalars(child(body, "data")),
		}
		if nodeID := input.Fields[issueNodeIDField]; nodeID != "" {
			data["issue"] = map[string]string{"node_id": nodeID}
		}

		var rendered bytes.Buffer

		err = tmpl.Execute(&rendered, data)
		if err != nil {
			return Call{}, fmt.Errorf("render template: %w", err)
		}

		workflowID = rendered.String()
	}

	if workflowID == "" {
		return Call{}, errEmptyID
	}

	return Call{
		WorkflowID: workflowID, WorkflowType: r.WorkflowType, Signal: r.Signal, RejectDuplicate: r.RejectDuplicate,
		Input: input,
	}, nil
}

// buildKey returns an explicit build_key or a key derived from a canonical agent/build PR branch.
func buildKey(body, pull map[string]any) string {
	if key := cmp.Or(text(body["build_key"]), text(pull["build_key"])); key != "" {
		return key
	}

	return buildBranchKey(text(child(pull, "head")["ref"]))
}

// routingFields projects the routing values of the body into the workflow
// input and keeps the serialized input under 8 KiB.
func routingFields(body map[string]any, input *Input) error {
	issue := child(body, "issue")
	pull := child(body, "pull_request")
	head := child(pull, "head")
	number := cmp.Or(text(body[numberField]), text(pull[numberField]), text(issue[numberField]))
	branch := cmp.Or(strings.TrimPrefix(text(body["ref"]), "refs/heads/"), text(head["ref"]))
	all := map[string]string{
		"action": text(body["action"]), "branch": branch,
		"sender":         text(child(body, "sender")["login"]),
		"head_sha":       text(head["sha"]),
		numberField:      number,
		issueNodeIDField: text(issue["node_id"]),
		"issue_type":     text(child(issue, "type")["name"]),
		"build_key":      buildKey(body, pull),
		"workflowid":     text(body["workflowid"]),
		"correlationid":  text(body["correlationid"]), "causationid": text(body["causationid"]),
	}
	input.Fields = make(map[string]string, len(all))

	optional := make([]string, 0, len(all))

	for _, name := range slices.Sorted(maps.Keys(all)) {
		value := all[name]

		switch {
		case value == "":
		case len(value) > maxField:
			input.FieldsDropped = append(input.FieldsDropped, name)
		default:
			input.Fields[name] = value
			if name != numberField && name != issueNodeIDField {
				optional = append(optional, name)
			}
		}
	}

	slices.SortFunc(optional, func(a, b string) int {
		return cmp.Or(cmp.Compare(len(all[b]), len(all[a])), strings.Compare(b, a))
	})

	for index := 0; ; index++ {
		encoded, err := input.MarshalJSON()
		if err != nil || len(encoded) < maxInputSize {
			return err
		}

		if index == len(optional) {
			return errInputTooLarge
		}

		name := optional[index]
		delete(input.Fields, name)
		input.FieldsDropped = append(input.FieldsDropped, name)
	}
}

func decode(payload []byte) map[string]any {
	var body map[string]any

	decoder := json.NewDecoder(bytes.NewReader(payload))
	decoder.UseNumber()

	if decoder.Decode(&body) != nil {
		return nil
	}

	return body
}

func child(body map[string]any, name string) map[string]any {
	if value, ok := body[name].(map[string]any); ok {
		return value
	}

	return nil
}

func scalars(body map[string]any) map[string]string {
	out := make(map[string]string, len(body))

	for name, value := range body {
		if _, nested := value.(map[string]any); !nested {
			out[name] = text(value)
		}
	}

	return out
}

func text(value any) string {
	if value == nil {
		return ""
	}

	return fmt.Sprint(value)
}
