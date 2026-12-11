// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package derive

import (
	"context"
	"encoding/json"
	"errors"
	"testing"
)

const notification = `{"receiver":"dispatcher","status":"firing","groupKey":"{}:{alertname=\"x\"}",` +
	`"externalURL":"http://grafana","alerts":[` +
	`{"status":"firing","fingerprint":"aa11","labels":{"alertname":"x"}},` +
	itemBB22 + `,` +
	`{"status":"resolved","fingerprint":"cc33","labels":{"alertname":"z"}}]}`

const itemBB22 = `{"status":"firing","fingerprint":"bb22","url":"http://g/?a=1&b=<2>","labels":{"alertname":"y"}}`

var errDown = errors.New("jetstream down")

// store drops a repeated message ID the way JetStream does, and fails the
// publish number failAt (counting from one) when it is set.
type store struct {
	byID   map[string]Message
	order  []string
	calls  int
	failAt int
}

func newStore(failAt int) *store {
	return &store{byID: map[string]Message{}, order: nil, calls: 0, failAt: failAt}
}

func (s *store) Publish(_ context.Context, msg Message) error {
	s.calls++
	if s.calls == s.failAt {
		return errDown
	}

	if _, dup := s.byID[msg.ID]; !dup {
		s.byID[msg.ID] = msg
		s.order = append(s.order, msg.ID)
	}

	return nil
}

func parent() Parent {
	return Parent{
		Provider: "grafana", Name: "alert", Delivery: "gf-1", Seq: 9, Traceparent: "00-trace-01",
		Body: []byte(notification),
	}
}

func TestDeriveSplitsAndRepeatIsDuplicate(t *testing.T) {
	t.Parallel()

	msgs := newStore(0)
	deriver := Deriver{Publisher: msgs}

	for range 2 {
		err := deriver.Derive(t.Context(), parent())
		if err != nil {
			t.Fatalf("derive: %v", err)
		}
	}

	if len(msgs.order) != 3 || msgs.calls != 6 {
		t.Fatalf("stored %d of %d publishes, want 3 of 6", len(msgs.order), msgs.calls)
	}

	first := msgs.byID["derived:grafana:gf-1:aa11"]
	if first.Subject != "events.derived.grafana_alert" {
		t.Fatalf("subject %q", first.Subject)
	}

	want := map[string]string{
		"Event-Provider": "derived", "Event-Name": "grafana_alert", "Event-Delivery": "gf-1.aa11",
		"Event-Parent-Seq": "9", "Event-Parent-Provider": "grafana", "traceparent": "00-trace-01",
		"Event-Body-SHA256": bodyHash(first.Body),
	}
	for name, value := range want {
		if first.Header[name] != value {
			t.Fatalf("header %s = %q, want %q", name, first.Header[name], value)
		}
	}

	if _, signed := first.Header["Event-Signature-Verified"]; signed {
		t.Fatal("a derived event carries no signature header")
	}
}

func TestDerivedBodyKeepsSharedFieldsAndItem(t *testing.T) {
	t.Parallel()

	msgs := newStore(0)

	err := Deriver{Publisher: msgs}.Derive(t.Context(), parent())
	if err != nil {
		t.Fatalf("derive: %v", err)
	}

	var body map[string]json.RawMessage

	err = json.Unmarshal(msgs.byID["derived:grafana:gf-1:bb22"].Body, &body)
	if err != nil {
		t.Fatalf("decode body: %v", err)
	}

	if string(body["item"]) != itemBB22 {
		t.Fatalf("item %s", body["item"])
	}

	if string(body["receiver"]) != `"dispatcher"` || string(body["status"]) != `"firing"` ||
		string(body["externalURL"]) != `"http://grafana"` {
		t.Fatalf("shared fields %v", body)
	}

	if _, kept := body["alerts"]; kept {
		t.Fatal("the batch's alerts stay out of a derived body")
	}

	if string(body["parent"]) != `{"delivery":"gf-1","provider":"grafana","seq":9}` {
		t.Fatalf("parent %s", body["parent"])
	}
}

func TestDerivedAndOtherEventsDeriveNothing(t *testing.T) {
	t.Parallel()

	for _, ids := range [][2]string{{"derived", "grafana_alert"}, {"github", "pull_request"}} {
		msgs := newStore(0)
		event := parent()
		event.Provider, event.Name = ids[0], ids[1]

		err := Deriver{Publisher: msgs}.Derive(t.Context(), event)
		if err != nil || msgs.calls != 0 {
			t.Fatalf("%v: err %v, %d publishes, want none", ids, err, msgs.calls)
		}
	}
}

func TestPublishFailureLeavesParentUnacknowledged(t *testing.T) {
	t.Parallel()

	msgs := newStore(2)

	err := Deriver{Publisher: msgs}.Derive(t.Context(), parent())
	if !errors.Is(err, errDown) {
		t.Fatalf("err %v, want the publish error, so the parent is not acknowledged", err)
	}

	if msgs.calls != 2 {
		t.Fatalf("%d publishes, want the loop to stop at the failure", msgs.calls)
	}
}

func TestMalformedNotificationFails(t *testing.T) {
	t.Parallel()

	for _, body := range []string{`not json`, `{"alerts":[{"status":"firing"}]}`} {
		event := parent()
		event.Body = []byte(body)

		err := Deriver{Publisher: newStore(0)}.Derive(t.Context(), event)
		if !errors.Is(err, ErrMalformed) {
			t.Fatalf("body %q: err %v, want ErrMalformed", body, err)
		}
	}
}
