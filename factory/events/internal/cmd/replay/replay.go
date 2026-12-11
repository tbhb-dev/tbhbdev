// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package replay is the replay leaf: it posts each recorded delivery, signed with a test secret, to an events
// service under test and compares what the service stored with what it was sent.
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
	"io/fs"
	"net/http"

	"go.tbhb.dev/tbhbdev/factory/events/envelope"
)

// ErrNotStored is what a Fetch returns for a delivery the service did not publish.
var ErrNotStored = errors.New("delivery not stored")

// Message is a stored event as read back from the service under test.
type Message struct {
	Subject string
	Header  map[string]string
	Body    []byte
}

// Fetch reads the stored message of a delivery, or returns ErrNotStored.
type Fetch func(ctx context.Context, delivery string) (Message, error)

// Report lists the deliveries that differ, each kind of difference on its own.
type Report struct {
	Bodies   []string
	Subjects []string
	Headers  []string
	Statuses []string
	Posted   int
}

type entry struct {
	File     string `json:"file"`
	Event    string `json:"event"`
	Delivery string `json:"delivery"`
}

// Run posts every delivery that manifest.json of corpus lists to target, signed with secret. A body over the
// store budget must be answered 413 and not stored; any other must be answered 202 and stored unchanged.
func Run(
	ctx context.Context, client *http.Client, target string, secret []byte, corpus fs.FS, fetch Fetch,
) (Report, error) {
	var report Report

	manifest, err := fs.ReadFile(corpus, "manifest.json")
	if err != nil {
		return report, fmt.Errorf("read corpus manifest: %w", err)
	}

	var entries []entry

	err = json.Unmarshal(manifest, &entries)
	if err != nil {
		return report, fmt.Errorf("decode corpus manifest: %w", err)
	}

	for _, item := range entries {
		body, readErr := fs.ReadFile(corpus, item.File)
		if readErr != nil {
			return report, fmt.Errorf("read corpus file: %w", readErr)
		}

		err = replayOne(ctx, client, target, secret, item, body, fetch, &report)
		if err != nil {
			return report, err
		}

		report.Posted++
	}

	return report, nil
}

func replayOne(
	ctx context.Context, client *http.Client, target string, secret []byte, item entry, body []byte, fetch Fetch,
	report *Report,
) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, target+"/webhooks/github", bytes.NewReader(body))
	if err != nil {
		return fmt.Errorf("build request for %s: %w", item.Delivery, err)
	}

	mac := hmac.New(sha256.New, secret)
	_, _ = mac.Write(body)

	req.Header.Set("X-Hub-Signature-256", "sha256="+hex.EncodeToString(mac.Sum(nil)))
	req.Header.Set("X-Github-Event", item.Event)
	req.Header.Set("X-Github-Delivery", item.Delivery)

	resp, err := client.Do(req)
	if err != nil {
		return fmt.Errorf("post %s: %w", item.Delivery, err)
	}

	_ = resp.Body.Close()

	want := http.StatusAccepted
	if len(body) > envelope.MaxBody {
		want = http.StatusRequestEntityTooLarge
	}

	if resp.StatusCode != want {
		report.Statuses = append(report.Statuses,
			fmt.Sprintf("%s: status %d, want %d", item.Delivery, resp.StatusCode, want))
	}

	stored, err := fetch(ctx, item.Delivery)

	switch {
	case want != http.StatusAccepted && errors.Is(err, ErrNotStored):
	case want != http.StatusAccepted && err == nil:
		report.Statuses = append(report.Statuses, item.Delivery+": stored although rejected")
	case err != nil:
		return fmt.Errorf("read stored %s: %w", item.Delivery, err)
	default:
		compare(item, body, stored, report)
	}

	return nil
}

// compare checks the body, the subject and the headers of one stored delivery apart from each other.
func compare(item entry, sent []byte, stored Message, report *Report) {
	if !bytes.Equal(sent, stored.Body) {
		report.Bodies = append(report.Bodies, item.Delivery)
	}

	if want := "events.github." + item.Event; stored.Subject != want {
		report.Subjects = append(report.Subjects,
			fmt.Sprintf("%s: subject %q, want %q", item.Delivery, stored.Subject, want))
	}

	for name, want := range map[string]string{
		"Event-Provider":           "github",
		"Event-Name":               item.Event,
		"Event-Delivery":           item.Delivery,
		"Event-Signature-Verified": "true",
		envelope.BodyHashHeader:    envelope.BodyHash(sent),
	} {
		if got := stored.Header[name]; got != want {
			report.Headers = append(report.Headers,
				fmt.Sprintf("%s: header %s %q, want %q", item.Delivery, name, got, want))
		}
	}
}
