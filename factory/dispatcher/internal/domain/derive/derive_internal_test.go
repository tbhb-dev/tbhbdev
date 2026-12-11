// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package derive

import (
	"context"
	"encoding/json"
	"errors"
	"slices"
	"testing"
)

const notification = `{"receiver":"dispatcher","status":"firing","groupKey":"{}:{alertname=\"x\"}",
"externalURL":"http://grafana.example","title":"[FIRING:3]",
"alerts":[{"status":"firing","fingerprint":"aa11","labels":{"alertname":"x"}},
{"status":"firing","fingerprint":"bb22","labels":{"alertname":"y"}},
{"status":"resolved","labels":{"alertname":"z"}}]}`

func parent(provider, name, body string) Parent {
	return Parent{
		Provider: provider, Name: name, Delivery: "gf-1", Traceparent: "00-trace-01-01",
		Seq: 42, Payload: []byte(body),
	}
}

func TestSplitMakesOneMessagePerAlert(t *testing.T) {
	t.Parallel()

	msgs, err := Split(parent("grafana", "alert", notification))
	if err != nil {
		t.Fatal(err)
	}

	var first Message

	ids := make([]string, 0, len(msgs))

	for index, msg := range msgs {
		ids = append(ids, msg.ID)

		if index == 0 {
			first = msg
		}
	}

	// An alert without a fingerprint is keyed by its index.
	wantIDs := []string{"derived:grafana:gf-1:aa11", "derived:grafana:gf-1:bb22", "derived:grafana:gf-1:2"}
	if !slices.Equal(ids, wantIDs) {
		t.Fatalf("IDs %v", ids)
	}

	if first.Subject != "events.derived.grafana_alert" {
		t.Errorf("subject %q", first.Subject)
	}

	want := map[string]string{
		"Event-Provider": "derived", "Event-Name": "grafana_alert", "Event-Delivery": "gf-1.aa11",
		"Event-Parent-Seq": "42", "Event-Parent-Provider": "grafana", "traceparent": "00-trace-01-01",
	}
	for name, value := range want {
		if first.Header[name] != value {
			t.Errorf("header %s = %q, want %q", name, first.Header[name], value)
		}
	}

	if _, signed := first.Header["Event-Signature-Verified"]; signed || first.Header["Event-Body-SHA256"] == "" {
		t.Errorf("headers %v", first.Header)
	}

	var body map[string]json.RawMessage

	err = json.Unmarshal(first.Body, &body)
	if err != nil {
		t.Fatal(err)
	}

	if _, kept := body["alerts"]; kept || string(body["receiver"]) != `"dispatcher"` ||
		string(body["parent"]) != `{"delivery":"gf-1","provider":"grafana","seq":42}` ||
		string(body["item"]) != `{"status":"firing","fingerprint":"aa11","labels":{"alertname":"x"}}` {
		t.Errorf("body %s", first.Body)
	}
}

func TestSplitNeverDerivesAgain(t *testing.T) {
	t.Parallel()

	for _, input := range []Parent{
		parent("derived", "grafana_alert", notification),
		parent("github", "push", `{"alerts":[{}]}`),
		parent("grafana", "alert", `{"alerts":[]}`),
	} {
		msgs, err := Split(input)
		if err != nil || len(msgs) != 0 {
			t.Errorf("%s/%s: %d messages, err %v", input.Provider, input.Name, len(msgs), err)
		}
	}
}

func TestSplitRefusesBrokenBody(t *testing.T) {
	t.Parallel()

	_, err := Split(parent("grafana", "alert", `{"alerts":`))
	if !errors.Is(err, ErrBody) {
		t.Fatalf("err %v", err)
	}
}

func TestPublishAllOrFail(t *testing.T) {
	t.Parallel()

	var sent []string

	publish := func(_ context.Context, msg Message) error {
		sent = append(sent, msg.ID)

		if len(sent) == 2 {
			return errPublish
		}

		return nil
	}

	err := Publish(t.Context(), parent("grafana", "alert", notification), publish)
	if !errors.Is(err, errPublish) || len(sent) != 2 {
		t.Fatalf("err %v after %v", err, sent)
	}

	sent = slices.Delete(sent, 0, len(sent))

	err = Publish(t.Context(), parent("grafana", "alert", notification), func(_ context.Context, msg Message) error {
		sent = append(sent, msg.ID)

		return nil
	})
	if err != nil || len(sent) != 3 {
		t.Fatalf("err %v after %v", err, sent)
	}
}

var errPublish = errors.New("not acknowledged")
