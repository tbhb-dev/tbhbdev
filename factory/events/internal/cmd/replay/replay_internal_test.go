// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package replay

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	"go.tbhb.dev/tbhbdev/factory/support/output"
)

const (
	secret = "replay fixture"
	budget = 26 << 20
)

// service stands in for the events service: it checks the signature, refuses bodies over the budget, and keeps
// what it accepts.
type service struct {
	// damage changes the stored body of one delivery.
	damage string
	stored []Stored
	mu     sync.Mutex
}

func newService(damage string) *service {
	return &service{damage: damage, stored: nil, mu: sync.Mutex{}}
}

func (svc *service) ServeHTTP(response http.ResponseWriter, request *http.Request) {
	body, err := io.ReadAll(request.Body)
	mac := hmac.New(sha256.New, []byte(secret))
	_, _ = mac.Write(body)

	switch {
	case err != nil || len(body) == 0:
		response.WriteHeader(http.StatusBadRequest)

		return
	case len(body) > budget:
		response.WriteHeader(http.StatusRequestEntityTooLarge)

		return
	case request.Header.Get("X-Hub-Signature-256") != "sha256="+hex.EncodeToString(mac.Sum(nil)):
		response.WriteHeader(http.StatusUnauthorized)

		return
	}

	event, delivery := request.Header.Get("X-Github-Event"), request.Header.Get("X-Github-Delivery")
	msgID := "github:" + delivery
	digest := sha256.Sum256(body)

	if svc.damage != "" && strings.HasPrefix(delivery, svc.damage+"-") {
		body = append([]byte("x"), body[1:]...)
	}

	svc.mu.Lock()
	defer svc.mu.Unlock()

	// Like JetStream, accept a repeated message ID without storing it again.
	if slices.ContainsFunc(svc.stored, func(msg Stored) bool { return msg.Header["Nats-Msg-Id"] == msgID }) {
		response.WriteHeader(http.StatusAccepted)

		return
	}

	svc.stored = append(svc.stored, Stored{
		Sequence: uint64(len(svc.stored) + 1),
		Subject:  "events.github." + event,
		Header: map[string]string{
			"Event-Provider": "github", "Event-Name": event, "Event-Delivery": delivery,
			"Event-Received-At": time.Now().UTC().Format(time.RFC3339Nano), "Event-Signature-Verified": "true",
			"Event-Body-SHA256": hex.EncodeToString(digest[:]), "Nats-Msg-Id": msgID,
		},
		Body: body,
	})

	response.WriteHeader(http.StatusAccepted)
}

func (svc *service) latest(_ context.Context, subject string) (Stored, bool, error) {
	svc.mu.Lock()
	defer svc.mu.Unlock()

	for _, msg := range slices.Backward(svc.stored) {
		if msg.Subject == subject {
			return msg, true, nil
		}
	}

	var none Stored

	return none, false, nil
}

func replayCorpus(t *testing.T, svc *service) (string, error) {
	t.Helper()

	server := httptest.NewServer(svc)
	t.Cleanup(server.Close)

	var stdout strings.Builder

	streams := output.Streams{
		Stdout: &stdout, Stderr: io.Discard, StdinTTY: false, StdoutTTY: false, StderrTTY: false,
	}

	writer, err := output.Resolve(nil, output.Plain, map[string]string{}, streams)
	if err != nil {
		t.Fatal(err)
	}

	err = Run(t.Context(), writer, Options{
		Target: server.URL, Secret: []byte(secret), Budget: budget, Latest: svc.latest,
		Corpus: os.DirFS("../../../testdata/corpus"),
	})

	return stdout.String(), err
}

func TestReplayMatchesStoredDeliveries(t *testing.T) {
	t.Parallel()

	svc := newService("")

	out, err := replayCorpus(t, svc)
	if err != nil {
		t.Fatal(err)
	}

	// 21 corpus bodies and the 25 MiB body are stored; the body over the budget is not.
	if !strings.Contains(out, "replayed 23 deliveries") || len(svc.stored) != 22 {
		t.Fatalf("output %q with %d stored", out, len(svc.stored))
	}
}

func TestReplayReportsAChangedBody(t *testing.T) {
	t.Parallel()

	_, err := replayCorpus(t, newService("corpus-pull_request-opened"))
	if err == nil || !strings.Contains(err.Error(), "corpus-pull_request-opened-") ||
		strings.Contains(err.Error(), "headers") {
		t.Fatalf("want one body mismatch, got %v", err)
	}
}

func TestReplayRerunsOnTheSameStore(t *testing.T) {
	t.Parallel()

	svc := newService("")

	for range 2 {
		_, err := replayCorpus(t, svc)
		if err != nil {
			t.Fatal(err)
		}
	}

	if len(svc.stored) != 44 {
		t.Fatalf("%d stored after two runs", len(svc.stored))
	}
}
