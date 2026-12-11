// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package route applies the routing table to one event and gives each
// matching rule a durable outcome before the event is acknowledged.
package route

import (
	"bytes"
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
	fieldsBudget = 6 << 10
	maxField     = 1 << 10
	maxBackoff   = 5 * time.Minute
	doublings    = 9
)

var (
	// ErrNotFound is Temporal's answer when the workflow does not exist.
	ErrNotFound = errors.New("workflow not found")
	// ErrAlreadyStarted is Temporal's answer when the workflow ID is in use.
	ErrAlreadyStarted = errors.New("workflow already started")
	// ErrTransient wraps a Temporal answer that is worth retrying.
	ErrTransient = errors.New("temporal unavailable")

	errEmptyID = errors.New("workflow ID is empty")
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
type Rule struct {
	Name             string
	Provider         string
	WorkflowID       string
	WorkflowType     string
	Events           []string
	Actions          []string
	IDFromWorkflowID bool
	DropNotFound     bool
	RejectDuplicate  bool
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
	settled := true

	for _, rule := range d.Rules {
		if rule.matches(event, body) && !d.settle(ctx, rule, event, body) {
			settled = false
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
	return r.Provider == event.Provider && slices.Contains(r.Events, event.Name) &&
		(len(r.Actions) == 0 || slices.Contains(r.Actions, text(body["action"])))
}

func (r Rule) call(event Event, body map[string]any) (Call, error) {
	fields, dropped := routingFields(body)
	workflowID := text(body["workflowid"])

	if !r.IDFromWorkflowID {
		tmpl, err := template.New(r.Name).Option("missingkey=error").Parse(r.WorkflowID)
		if err != nil {
			return Call{}, fmt.Errorf("parse template: %w", err)
		}

		var rendered bytes.Buffer

		err = tmpl.Execute(&rendered, map[string]any{
			"repository": event.Repository, "number": fields["number"], "data": scalars(child(body, "data")),
		})
		if err != nil {
			return Call{}, fmt.Errorf("render template: %w", err)
		}

		workflowID = rendered.String()
	}

	if workflowID == "" {
		return Call{}, errEmptyID
	}

	return Call{
		WorkflowID: workflowID, WorkflowType: r.WorkflowType, RejectDuplicate: r.RejectDuplicate,
		Input: Input{
			Seq: event.Seq, Provider: event.Provider, Event: event.Name, Delivery: event.Delivery,
			Repository: event.Repository, ReceivedAt: event.ReceivedAt, Rule: r.Name,
			Fields: fields, FieldsDropped: dropped,
		},
	}, nil
}

// routingFields returns the routing values of the body. A value past 1 KiB,
// or one that would take the values past 6 KiB together, is left out and its
// name listed. That keeps the input under 8 KiB.
func routingFields(body map[string]any) (map[string]string, []string) {
	all := map[string]string{
		"action": text(body["action"]), "branch": branch(body),
		"sender":   text(child(body, "sender")["login"]),
		"head_sha": text(child(child(body, "pull_request"), "head")["sha"]),
		"number":   number(body), "workflowid": text(body["workflowid"]),
		"correlationid": text(body["correlationid"]), "causationid": text(body["causationid"]),
	}
	fields := make(map[string]string, len(all))
	used := 0

	var dropped []string

	for _, name := range slices.Sorted(maps.Keys(all)) {
		value := all[name]

		switch {
		case value == "":
		case len(value) > maxField || used+len(value) > fieldsBudget:
			dropped = append(dropped, name)
		default:
			fields[name] = value
			used += len(value)
		}
	}

	return fields, dropped
}

func decode(payload []byte) map[string]any {
	var body map[string]any

	decoder := json.NewDecoder(bytes.NewReader(payload))
	decoder.UseNumber()

	err := decoder.Decode(&body)
	if err != nil {
		return nil
	}

	return body
}

func child(body map[string]any, name string) map[string]any {
	value, ok := body[name].(map[string]any)
	if !ok {
		return nil
	}

	return value
}

// number returns the pull request number. A projected GitHub delivery keeps it
// only under pull_request, not at the top level.
func number(body map[string]any) string {
	if value := text(body["number"]); value != "" {
		return value
	}

	return text(child(body, "pull_request")["number"])
}

func branch(body map[string]any) string {
	return strings.TrimPrefix(text(body["ref"]), "refs/heads/")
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
	switch typed := value.(type) {
	case nil:
		return ""
	case string:
		return typed
	default:
		return fmt.Sprint(typed)
	}
}
