// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package recorder_test

import (
	"bytes"
	"fmt"
	"log/slog"
	"strings"
	"testing"
	"time"

	"go.opentelemetry.io/otel/sdk/metric/metricdata"

	sdkmetric "go.opentelemetry.io/otel/sdk/metric"

	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/store"
)

const (
	headSHA        = "0123abcd"
	headTimingLog  = "head timing"
	headTimingName = "github.pr.head.push_seconds"
)

func (f *fakeLedger) ReviewPR(key string) (store.ReviewPR, bool, error) {
	record, found := f.prs[key]

	return record, found, nil
}

func (f *fakeLedger) PutReviewPR(key string, record store.ReviewPR) error {
	f.prs[key] = record

	return nil
}

func at(minutes int) string {
	return clockNow().Add(-4*time.Hour + time.Duration(minutes)*time.Minute).Format(time.RFC3339)
}

// headDeliveries are the events of one head: a push, then a result, an
// approval and a merge, each at the given minute after the push.
func headDeliveries(sha string, result, approval, merge int) [][2]string {
	repo := `"repository":{"full_name":"` + repositoryName + `"}`

	return [][2]string{
		{pullRequestEvent, fmt.Sprintf(`{%s,"action":"synchronize","pull_request":{"node_id":%q,`+
			`"updated_at":%q,"head":{"sha":%q}}}`, repo, nodeID, at(0), sha)},
		{checkRunEvent, fmt.Sprintf(`{%s,"action":"completed","check_run":{"id":5,"name":"conclusion",`+
			`"head_sha":%q,"completed_at":%q}}`, repo, sha, at(result))},
		{"pull_request_review", fmt.Sprintf(`{%s,"action":"submitted","review":{"state":"APPROVED",`+
			`"commit_id":%q,"submitted_at":%q}}`, repo, sha, at(approval))},
		{pullRequestEvent, fmt.Sprintf(`{%s,"action":"closed","pull_request":{"node_id":%q,"merged":true,`+
			`"merged_at":%q,"closed_at":%q,"head":{"sha":%q}}}`, repo, nodeID, at(merge), at(merge), sha)},
	}
}

// headSeconds returns the recorded count and sum by stage.
func headSeconds(t *testing.T, reader *sdkmetric.ManualReader) map[string][2]float64 {
	t.Helper()

	var data metricdata.ResourceMetrics

	err := reader.Collect(t.Context(), &data)
	if err != nil {
		t.Fatal(err)
	}

	got := map[string][2]float64{}

	for _, scope := range data.ScopeMetrics {
		for _, measurement := range scope.Metrics {
			histogram, ok := measurement.Data.(metricdata.Histogram[float64])
			if measurement.Name != headTimingName || !ok || measurement.Unit != "s" {
				continue
			}

			for _, point := range histogram.DataPoints {
				stage, _ := point.Attributes.Value("stage")
				got[stage.AsString()] = [2]float64{float64(point.Count), point.Sum}
			}
		}
	}

	return got
}

func TestRecordHeadTiming(t *testing.T) {
	t.Parallel()

	var logs bytes.Buffer

	consumer, reader := newRecorderWithLogger(t, newLedger(nil), slog.New(slog.NewJSONHandler(&logs, nil)))
	deliveries := headDeliveries(headSHA, 10, 25, 40)

	// A replay of every delivery must not record a second time.
	for range 2 {
		for _, delivery := range deliveries {
			err := consumer.Record(t.Context(), delivery[0], []byte(delivery[1]))
			if err != nil {
				t.Fatal(err)
			}
		}
	}

	want := map[string][2]float64{"result": {1, 600}, "approval": {1, 1500}, "merge": {1, 2400}}

	got := headSeconds(t, reader)
	for stage, value := range want {
		if got[stage] != value {
			t.Fatalf("%s = %v, want %v (all: %v)", stage, got[stage], value, got)
		}
	}

	for _, stage := range []string{"result", "approval", "merge"} {
		line := fmt.Sprintf(`"msg":%q,"repository":%q,"head_sha":%q,"stage":%q`,
			headTimingLog, repositoryName, headSHA, stage)
		if !strings.Contains(logs.String(), line) || strings.Count(logs.String(), line) != 1 {
			t.Fatalf("want one log line %s in %s", line, logs.String())
		}
	}
}

func TestRecordHeadTimingSkips(t *testing.T) {
	t.Parallel()

	for _, test := range []struct {
		name  string
		edit  func(index int, body string) string
		stage string
	}{
		{"push never seen", func(index int, body string) string {
			if index == 0 {
				return `{"action":"labeled"}`
			}

			return body
		}, ""},
		{"review is not an approval", func(index int, body string) string {
			return strings.Replace(body, "APPROVED", "COMMENTED", 1)
		}, "approval"},
		{"check is not the conclusion", func(index int, body string) string {
			return strings.Replace(body, `"name":"conclusion"`, `"name":"build"`, 1)
		}, "result"},
		{"closed without a merge", func(index int, body string) string {
			return strings.Replace(body, `"merged":true`, `"merged":false`, 1)
		}, "merge"},
		{"result before the push", func(index int, body string) string {
			return strings.Replace(body, at(10), at(-5), 1)
		}, "result"},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			consumer, reader := newRecorder(t)

			for index, delivery := range headDeliveries(headSHA, 10, 25, 40) {
				err := consumer.Record(t.Context(), delivery[0], []byte(test.edit(index, delivery[1])))
				if err != nil {
					t.Fatal(err)
				}
			}

			got := headSeconds(t, reader)
			if test.stage == "" {
				if len(got) != 0 {
					t.Fatalf("recorded %v without a known push", got)
				}

				return
			}

			if _, found := got[test.stage]; found || len(got) != 2 {
				t.Fatalf("stage %s recorded or others missing: %v", test.stage, got)
			}
		})
	}
}

func TestRecordHeadTimingTooOld(t *testing.T) {
	t.Parallel()

	ledger := newLedger(nil)
	ledger.prs["example/widgets\x00"+headSHA] = store.ReviewPR{UpdatedAt: clockNow().Add(-72 * time.Hour)}
	consumer, reader := newRecorderWith(t, ledger)

	body := fmt.Sprintf(`{"repository":{"full_name":%q},"action":"submitted","review":`+
		`{"state":"approved","commit_id":%q,"submitted_at":%q}}`,
		repositoryName, headSHA, clockNow().Add(-48*time.Hour).Format(time.RFC3339))

	err := consumer.Record(t.Context(), "pull_request_review", []byte(body))
	if err != nil {
		t.Fatal(err)
	}

	if got := headSeconds(t, reader); len(got) != 0 {
		t.Fatalf("recorded a milestone older than a day: %v", got)
	}

}
