// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package replay is the replay leaf: it signs each recorded delivery with a test secret, posts it to an events
// service under test, and compares what the service stored with what it was sent.
package replay

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"maps"
	"net/http"
	"strconv"
	"strings"
	"time"

	"go.tbhb.dev/tbhbdev/factory/support/output"

	natsjs "github.com/nats-io/nats.go/jetstream"

	"go.tbhb.dev/tbhbdev/factory/events/envelope"
	"go.tbhb.dev/tbhbdev/factory/events/internal/adapters/jetstream"
	"go.tbhb.dev/tbhbdev/factory/events/internal/domain/health"
)

const (
	largeBody  = 25 << 20
	largeEvent = "ping"
	// extraDeliveries counts the 25 MiB body and the body over the budget.
	extraDeliveries = 2
)

// errMismatch reports a difference between what was sent and what the service answered or stored.
var errMismatch = errors.New("replay mismatch")

// Stored is a message as the store holds it.
type Stored struct {
	Header   map[string]string
	Subject  string
	Body     []byte
	Sequence uint64
}

// Latest returns the newest stored message on subject, and false when the subject has none.
type Latest func(ctx context.Context, subject string) (Stored, bool, error)

// Options names the service under test and the deliveries to replay.
type Options struct {
	// Latest reads the store of the service.
	Latest Latest
	// Target is the base URL of the service.
	Target string
	// Corpus holds manifest.json and the bodies it lists.
	Corpus fs.FS
	// Secret signs every request.
	Secret []byte
	// Budget is the body size above which the service answers 413.
	Budget int
}

// Connect returns the reader of the EVENTS stream of the NATS server at url, for the user with the given JWT and NKey
// seed, and the function that closes the connection.
func Connect(url, jwt, seed string) (Latest, func(), error) {
	creds := jetstream.Credentials{JWT: jetstream.Secret(jwt), Seed: jetstream.Secret(seed)}

	conn, err := jetstream.Connect(url, creds, new(health.State))
	if err != nil {
		return nil, nil, fmt.Errorf("replay: %w", err)
	}

	bus, err := natsjs.New(conn)
	if err != nil {
		conn.Close()

		return nil, nil, fmt.Errorf("open JetStream: %w", err)
	}

	latest := func(ctx context.Context, subject string) (Stored, bool, error) {
		msg, found, newestErr := jetstream.Newest(ctx, bus, subject)

		return Stored(msg), found, newestErr
	}

	return latest, conn.Close, nil
}

type entry struct {
	Path     string `json:"path"`
	Event    string `json:"event"`
	Delivery string `json:"delivery"`
}

// Run replays the corpus, then a body of 25 MiB and a body one byte over the budget. It reports every mismatch of
// subject, header or body, and the number of deliveries replayed when there is none.
func Run(ctx context.Context, writer output.Writer, opts Options) error {
	raw, err := fs.ReadFile(opts.Corpus, "manifest.json")
	if err != nil {
		return fmt.Errorf("read corpus manifest: %w", err)
	}

	var entries []entry

	err = json.Unmarshal(raw, &entries)
	if err != nil {
		return fmt.Errorf("decode corpus manifest: %w", err)
	}

	var problems []error

	// JetStream drops a message whose ID it saw within the deduplication window, so every run sends fresh delivery IDs.
	run := strconv.FormatInt(time.Now().UnixNano(), 36)

	for _, item := range entries {
		body, readErr := fs.ReadFile(opts.Corpus, item.Path)
		if readErr != nil {
			return fmt.Errorf("read corpus body: %w", readErr)
		}

		problems = append(problems, opts.replay(ctx, item.Event, item.Delivery+"-"+run, body, http.StatusAccepted)...)
	}

	problems = append(problems, opts.replay(ctx, largeEvent, "replay-large-"+run, padded(largeBody), http.StatusAccepted)...)
	problems = append(
		problems,
		opts.replay(ctx, largeEvent, "replay-over-budget-"+run, padded(opts.Budget+1), http.StatusRequestEntityTooLarge)...,
	)

	if len(problems) > 0 {
		return fmt.Errorf("replay found %d mismatches: %w", len(problems), errors.Join(problems...))
	}

	count := len(entries) + extraDeliveries
	text := fmt.Sprintf("replayed %d deliveries: subjects, headers and bodies match", count)

	err = writer.Result(text, map[string]int{"deliveries": count})
	if err != nil {
		return fmt.Errorf("print replay result: %w", err)
	}

	return nil
}

// padded returns a JSON body of exactly size bytes.
func padded(size int) []byte {
	const prefix, suffix = `{"padding":"`, `"}`

	return []byte(prefix + strings.Repeat("x", size-len(prefix)-len(suffix)) + suffix)
}

// replay posts the signed body and checks the answer and the store. A body that is answered with anything other than
// 202 must leave the store as it was.
func (o Options) replay(ctx context.Context, event, delivery string, body []byte, want int) []error {
	subject, err := envelope.Filter("github", event)
	if err != nil {
		return []error{fmt.Errorf("%s: %w", delivery, err)}
	}

	before, _, err := o.Latest(ctx, subject)
	if err != nil {
		return []error{fmt.Errorf("%s: read the store: %w", delivery, err)}
	}

	status, err := o.post(ctx, event, delivery, body)
	if err != nil {
		return []error{fmt.Errorf("%s: %w", delivery, err)}
	}

	after, found, err := o.Latest(ctx, subject)
	if err != nil {
		return []error{fmt.Errorf("%s: read the store: %w", delivery, err)}
	}

	var problems []string

	if status != want {
		problems = append(problems, fmt.Sprintf("status %d, want %d", status, want))
	}

	switch {
	case want == http.StatusAccepted && !found:
		problems = append(problems, "nothing stored")
	case want == http.StatusAccepted:
		problems = append(problems, compare(after, subject, event, delivery, body)...)
	case after.Sequence != before.Sequence:
		problems = append(problems, "a rejected body was stored")
	}

	errs := make([]error, 0, len(problems))
	for _, problem := range problems {
		errs = append(errs, fmt.Errorf("%w: %s: %s", errMismatch, delivery, problem))
	}

	return errs
}

// compare checks the subject, the headers and the body of the stored message separately.
func compare(stored Stored, subject, event, delivery string, body []byte) []string {
	var problems []string

	if stored.Subject != subject {
		problems = append(problems, fmt.Sprintf("subject %q, want %q", stored.Subject, subject))
	}

	want := map[string]string{
		"Event-Provider":           "github",
		"Event-Name":               event,
		"Event-Delivery":           delivery,
		"Event-Signature-Verified": "true",
		envelope.BodyHashHeader:    envelope.BodyHash(body),
		// JetStream adds the message ID it deduplicates on to every message it persists.
		"Nats-Msg-Id": "github:" + delivery,
	}

	got := maps.Clone(stored.Header)
	// The service stamps the time of receipt, so only its presence can be checked.
	if got["Event-Received-At"] == "" {
		problems = append(problems, "header Event-Received-At is missing")
	}

	delete(got, "Event-Received-At")

	if !maps.Equal(got, want) {
		problems = append(problems, fmt.Sprintf("headers %v, want %v", got, want))
	}

	if !bytes.Equal(stored.Body, body) {
		problems = append(
			problems,
			fmt.Sprintf("body of %d bytes differs from the %d bytes sent", len(stored.Body), len(body)),
		)
	}

	return problems
}

// post signs body and sends it as the delivery of event, and returns the status.
func (o Options) post(ctx context.Context, event, delivery string, body []byte) (int, error) {
	mac := hmac.New(sha256.New, o.Secret)
	_, _ = mac.Write(body)

	req, err := http.NewRequestWithContext(ctx, http.MethodPost, o.Target+"/webhooks/github", bytes.NewReader(body))
	if err != nil {
		return 0, fmt.Errorf("build request: %w", err)
	}

	req.Header.Set("X-Hub-Signature-256", "sha256="+hex.EncodeToString(mac.Sum(nil)))
	req.Header.Set("X-Github-Event", event)
	req.Header.Set("X-Github-Delivery", delivery)

	response, err := http.DefaultClient.Do(req)
	if err != nil {
		return 0, fmt.Errorf("post delivery: %w", err)
	}

	defer func() { _ = response.Body.Close() }()

	_, err = io.Copy(io.Discard, response.Body)
	if err != nil {
		return 0, fmt.Errorf("read answer: %w", err)
	}

	return response.StatusCode, nil
}
