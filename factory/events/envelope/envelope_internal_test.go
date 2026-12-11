// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package envelope

import (
	"errors"
	"strings"
	"testing"
)

const (
	issuesEvent    = "issues"
	githubProvider = "github"
	receivedAt     = "2026-01-02T03:04:05Z"
)

// githubEnvelope is an issues event from delivery d1 with the given payload.
func githubEnvelope(payload []byte) Envelope {
	return Envelope{
		Provider: githubProvider, Event: issuesEvent, Delivery: "d1", ReceivedAt: receivedAt, Payload: payload,
	}
}

// eventEnvelope is an envelope with only the fields Validate reads.
func eventEnvelope(provider, event string, payload []byte) Envelope {
	return Envelope{Provider: provider, Event: event, Delivery: "", ReceivedAt: "", Payload: payload}
}

func TestSubjectAndDeliveryKey(t *testing.T) {
	t.Parallel()

	event := githubEnvelope(nil)
	if got := event.Subject(); got != "events.github.issues" {
		t.Errorf("Subject() = %q", got)
	}

	if got := event.DeliveryKey(); got != "github:d1" {
		t.Errorf("DeliveryKey() = %q", got)
	}
}

func TestFilter(t *testing.T) {
	t.Parallel()

	for _, test := range []struct{ provider, event, want string }{
		{"", "", "events.>"},
		{githubProvider, "", "events.github.*"},
		{"", "push", "events.*.push"},
		{githubProvider, "push", "events.github.push"},
		{"git*", "", ""},
		{githubProvider, "a.b", ""},
		{"", "a b", ""},
	} {
		got, err := Filter(test.provider, test.event)
		if got != test.want || (test.want == "") != errors.Is(err, ErrInvalidEvent) {
			t.Errorf("Filter(%q, %q) = %q, %v; want %q", test.provider, test.event, got, err, test.want)
		}
	}
}

func TestValidate(t *testing.T) {
	t.Parallel()

	for _, test := range []struct {
		want                  error
		name, provider, event string
		payload               string
	}{
		{nil, "plain event", githubProvider, issuesEvent, "{}"},
		{nil, "grafana alert status", GrafanaProvider, "alert.firing", "{}"},
		{nil, "grafana extra dot is still a dot", GrafanaProvider, "alert.", "{}"},
		{ErrInvalidEvent, "grafana wildcard", GrafanaProvider, "alert.*", "{}"},
		{ErrInvalidEvent, "empty", githubProvider, "", "{}"},
		{ErrInvalidEvent, "dotted", githubProvider, "issue.comment", "{}"},
		{ErrInvalidEvent, "star", githubProvider, "issue*", "{}"},
		{ErrInvalidEvent, "greater", githubProvider, "issue>", "{}"},
		{ErrInvalidEvent, "space", githubProvider, "issue comment", "{}"},
		{ErrInvalidEvent, "tab", githubProvider, "issue\tcomment", "{}"},
		{ErrInvalidEvent, "no-break space", githubProvider, "issue comment", "{}"},
		{ErrEmptyPayload, "empty payload", githubProvider, issuesEvent, ""},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			err := eventEnvelope(test.provider, test.event, []byte(test.payload)).Validate()
			if !errors.Is(err, test.want) {
				t.Errorf("Validate() = %v, want %v", err, test.want)
			}
		})
	}
}

func TestBodyHash(t *testing.T) {
	t.Parallel()

	const empty = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
	if got := BodyHash(nil); got != empty {
		t.Errorf("BodyHash(nil) = %q", got)
	}

	if got := BodyHash([]byte("abc")); got != "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad" {
		t.Errorf("BodyHash(abc) = %q", got)
	}
}

func TestGitHubPatterns(t *testing.T) {
	t.Parallel()

	for event, want := range map[string]bool{
		"issues": true, "pull_request_review_comment": true, "a": true, strings.Repeat("a", 64): true,
		"": false, "Issues": false, "1issue": false, "issue.>": false, "issue-x": false, strings.Repeat("a", 65): false,
	} {
		if got := ValidGitHubEvent(event); got != want {
			t.Errorf("ValidGitHubEvent(%q) = %t", event, got)
		}
	}

	for id, want := range map[string]bool{
		"1": true, "72d3162e-cc78-11e3-81ab-4c9367dc0958": true, "a_b-C": true, strings.Repeat("a", 128): true,
		"": false, "a b": false, "a:b": false, strings.Repeat("a", 129): false,
	} {
		if got := ValidGitHubDelivery(id); got != want {
			t.Errorf("ValidGitHubDelivery(%q) = %t", id, got)
		}
	}
}
