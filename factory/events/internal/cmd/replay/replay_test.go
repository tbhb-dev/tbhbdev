// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package replay_test

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"
	"testing/fstest"
	"time"

	"go.tbhb.dev/tbhbdev/factory/events/envelope"
	"go.tbhb.dev/tbhbdev/factory/events/internal/cmd/replay"
)

const manifest = `[{"file":"a.json","event":"push","delivery":"d-1"},{"file":"b.json","event":"ping","delivery":"d-2"}]`

func file(data string) *fstest.MapFile {
	return &fstest.MapFile{Data: []byte(data), Mode: 0, ModTime: time.Time{}, Sys: nil}
}

// service answers 202 and keeps each request as a faithful store would; tamper then changes what Fetch returns.
func service(t *testing.T, tamper func(*replay.Message)) (string, replay.Fetch) {
	t.Helper()

	var (
		lock   sync.Mutex
		stored = map[string]replay.Message{}
	)

	server := httptest.NewServer(http.HandlerFunc(func(response http.ResponseWriter, request *http.Request) {
		body, err := io.ReadAll(request.Body)
		if err != nil {
			response.WriteHeader(http.StatusBadRequest)

			return
		}

		event, delivery := request.Header.Get("X-Github-Event"), request.Header.Get("X-Github-Delivery")

		lock.Lock()
		defer lock.Unlock()

		stored[delivery] = replay.Message{
			Subject: "events.github." + event,
			Header: map[string]string{
				"Event-Provider": "github", "Event-Name": event, "Event-Delivery": delivery,
				"Event-Signature-Verified": "true", envelope.BodyHashHeader: envelope.BodyHash(body),
			},
			Body: body,
		}

		response.WriteHeader(http.StatusAccepted)
	}))
	t.Cleanup(server.Close)

	return server.URL, func(_ context.Context, delivery string) (replay.Message, error) {
		lock.Lock()
		defer lock.Unlock()

		message := stored[delivery]
		if tamper != nil {
			tamper(&message)
		}

		return message, nil
	}
}

// TestReportKeepsDifferencesApart changes the stored copy and expects each kind of difference on its own.
func TestReportKeepsDifferencesApart(t *testing.T) {
	t.Parallel()

	for name, test := range map[string]struct {
		tamper func(*replay.Message)
		bodies int
		other  int
	}{
		"faithful": {func(*replay.Message) {}, 0, 0},
		"body":     {func(m *replay.Message) { m.Body = append(m.Body, ' ') }, 2, 0},
		"subject":  {func(m *replay.Message) { m.Subject = "events.github.other" }, 0, 2},
		"header":   {func(m *replay.Message) { m.Header["Event-Name"] = "other" }, 0, 2},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			corpus := fstest.MapFS{
				"manifest.json": file(manifest),
				"a.json":        file(`{"a":1}`),
				"b.json":        file(`{"b":2}`),
			}

			url, fetch := service(t, test.tamper)

			report, err := replay.Run(t.Context(), http.DefaultClient, url, []byte("secret"), corpus, fetch)
			if err != nil {
				t.Fatalf("replay: %v", err)
			}

			others := len(report.Subjects) + len(report.Headers) + len(report.Statuses)
			if report.Posted != 2 || len(report.Bodies) != test.bodies || others != test.other {
				t.Errorf("report %+v", report)
			}
		})
	}
}
