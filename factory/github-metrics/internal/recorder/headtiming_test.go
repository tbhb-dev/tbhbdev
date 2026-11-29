// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package recorder_test

import (
	"bytes"
	"errors"
	"fmt"
	"log/slog"
	"strings"
	"testing"
	"time"

	"go.opentelemetry.io/otel/sdk/metric/metricdata"

	sdkmetric "go.opentelemetry.io/otel/sdk/metric"

	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/recorder"
	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/store"
)

const (
	headSHA        = "0123abcd"
	headTimingLog  = "head timing"
	headTimingName = "github.pr.head.push_seconds"
	stageResult    = "result"
	stageApproval  = "approval"
	stageMerge     = "merge"
)

func (f *fakeLedger) ReviewPR(key string) (store.ReviewPR, bool, error) {
	record, found := f.prs[key]

	return record, found, nil
}

func (f *fakeLedger) PutReviewPR(key string, record store.ReviewPR) error {
	if f.putErr != nil {
		return f.putErr
	}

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

// recordAll sends each delivery to the recorder.
func recordAll(t *testing.T, consumer *recorder.Recorder, deliveries [][2]string) {
	t.Helper()

	for _, delivery := range deliveries {
		err := consumer.Record(t.Context(), delivery[0], []byte(delivery[1]))
		if err != nil {
			t.Fatal(err)
		}
	}
}

func TestRecordHeadTiming(t *testing.T) {
	t.Parallel()

	var logs bytes.Buffer

	consumer, reader := newRecorderWithLogger(t, newLedger(nil), slog.New(slog.NewJSONHandler(&logs, nil)))
	deliveries := headDeliveries(headSHA, 10, 25, 40)

	// A replay of every delivery must not record a second time.
	recordAll(t, consumer, deliveries)
	recordAll(t, consumer, deliveries)

	want := map[string][2]float64{stageResult: {1, 600}, stageApproval: {1, 1500}, stageMerge: {1, 2400}}

	got := headSeconds(t, reader)
	for stage, value := range want {
		if got[stage] != value {
			t.Fatalf("%s = %v, want %v (all: %v)", stage, got[stage], value, got)
		}
	}

	for _, stage := range []string{stageResult, stageApproval, stageMerge} {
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
		name, stage, old, replacement string
		index, recorded               int
	}{
		{"push never seen", "", `"synchronize"`, `"labeled"`, 0, 0},
		{"review is not an approval", stageApproval, "APPROVED", "COMMENTED", 2, 2},
		{"check is not the conclusion", stageResult, `"name":"conclusion"`, `"name":"build"`, 1, 2},
		{"closed without a merge", stageMerge, `"merged":true`, `"merged":false`, 3, 2},
		{"result before the push", stageResult, at(10), at(-5), 1, 2},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			consumer, reader := newRecorder(t)

			deliveries := headDeliveries(headSHA, 10, 25, 40)
			deliveries[test.index][1] = strings.Replace(deliveries[test.index][1], test.old, test.replacement, 1)

			recordAll(t, consumer, deliveries)

			got := headSeconds(t, reader)
			if _, found := got[test.stage]; found || len(got) != test.recorded {
				t.Fatalf("stage %q recorded or others missing: %v", test.stage, got)
			}
		})
	}
}

func TestRecordHeadTimingTooOld(t *testing.T) {
	t.Parallel()

	ledger := newLedger(nil)
	ledger.prs["example/widgets\x00"+headSHA] = store.ReviewPR{
		ReadyAt:   time.Time{},
		UpdatedAt: clockNow().Add(-72 * time.Hour),
	}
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

// recordOrder sends the deliveries at the given indexes, in that order.
func recordOrder(t *testing.T, consumer *recorder.Recorder, deliveries [][2]string, order ...int) {
	t.Helper()

	for _, index := range order {
		recordAll(t, consumer, deliveries[index:index+1])
	}
}

func TestRecordHeadTimingBeforePush(t *testing.T) {
	t.Parallel()

	all := map[string][2]float64{stageResult: {1, 600}, stageApproval: {1, 1500}, stageMerge: {1, 2400}}

	for _, test := range []struct {
		name   string
		before []int
		after  []int
		want   map[string][2]float64
	}{
		{"result", []int{1}, []int{0}, map[string][2]float64{stageResult: {1, 600}}},
		{"approval", []int{2}, []int{0}, map[string][2]float64{stageApproval: {1, 1500}}},
		{"merge", []int{3}, []int{0}, map[string][2]float64{stageMerge: {1, 2400}}},
		{"all stages", []int{3, 2, 1}, []int{0}, all},
		{"replays", []int{3, 2, 1, 1, 2, 3}, []int{0, 0, 1, 2, 3, 0}, all},
		{"repeated approval keeps the first", []int{2, 2}, []int{0}, map[string][2]float64{stageApproval: {1, 1500}}},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			consumer, reader := newRecorder(t)
			deliveries := headDeliveries(headSHA, 10, 25, 40)

			recordOrder(t, consumer, deliveries, test.before...)

			if got := headSeconds(t, reader); len(got) != 0 {
				t.Fatalf("recorded before the push: %v", got)
			}

			recordOrder(t, consumer, deliveries, test.after...)

			got := headSeconds(t, reader)
			if len(got) != len(test.want) {
				t.Fatalf("recorded %v, want %v", got, test.want)
			}

			for stage, value := range test.want {
				if got[stage] != value {
					t.Fatalf("%s = %v, want %v (all: %v)", stage, got[stage], value, got)
				}
			}
		})
	}
}

func TestRecordHeadTimingPendingBeforePush(t *testing.T) {
	t.Parallel()

	consumer, reader := newRecorder(t)
	deliveries := headDeliveries(headSHA, 10, 25, 40)
	// The push lands after the result, so the result has a negative time.
	deliveries[0][1] = strings.Replace(deliveries[0][1], at(0), at(15), 1)

	recordOrder(t, consumer, deliveries, 1, 0)

	got := headSeconds(t, reader)
	if _, found := got[stageResult]; found || len(got) != 0 {
		t.Fatalf("recorded a stage that ended before the push: %v", got)
	}
}

func TestRecordHeadTimingPushNeverArrives(t *testing.T) {
	t.Parallel()

	consumer, reader := newRecorder(t)

	// recordAll fails the test on an error, so the deliveries must return nil.
	recordOrder(t, consumer, headDeliveries(headSHA, 10, 25, 40), 1, 2, 3)

	if got := headSeconds(t, reader); len(got) != 0 {
		t.Fatalf("recorded without a push: %v", got)
	}
}

func TestRecordHeadTimingPendingStoreError(t *testing.T) {
	t.Parallel()

	errPut := errors.New("put failed")
	consumer, _ := newRecorderWith(t, newLedger(func(l *fakeLedger) { l.putErr = errPut }))
	delivery := headDeliveries(headSHA, 10, 25, 40)[1]

	err := consumer.Record(t.Context(), delivery[0], []byte(delivery[1]))
	if !errors.Is(err, errPut) {
		t.Fatalf("error = %v, want %v", err, errPut)
	}
}
