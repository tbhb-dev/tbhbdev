// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package recorder_test

import (
	"bytes"
	"errors"
	"fmt"
	"log/slog"
	"maps"
	"strings"
	"testing"
	"time"

	"go.opentelemetry.io/otel/sdk/metric/metricdata"

	sdkmetric "go.opentelemetry.io/otel/sdk/metric"

	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/adapters/store"
	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/domain/recorder"
)

const (
	headSHA        = "0123abcd"
	headTimingLog  = "head timing"
	headTimingName = "github.pr.head.push_seconds"
	stageResult    = "result"
	stageApproval  = "approval"
	stageMerge     = "merge"
)

var errPut = errors.New("put failed")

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

// headDeliveries returns a push, result, approval and merge for one head.
func headDeliveries(pushMinute int) [][2]string {
	repo := `"repository":{"full_name":"` + repositoryName + `"}`

	return [][2]string{
		{pullRequestEvent, fmt.Sprintf(`{%s,"action":"synchronize","pull_request":{"node_id":%q,`+
			`"updated_at":%q,"head":{"sha":%q}}}`, repo, nodeID, at(pushMinute), headSHA)},
		{checkRunEvent, fmt.Sprintf(`{%s,"action":"completed","check_run":{"id":5,"name":"conclusion",`+
			`"head_sha":%q,"completed_at":%q}}`, repo, headSHA, at(10))},
		{"pull_request_review", fmt.Sprintf(`{%s,"action":"submitted","review":{"state":"APPROVED",`+
			`"commit_id":%q,"submitted_at":%q}}`, repo, headSHA, at(25))},
		{pullRequestEvent, fmt.Sprintf(`{%s,"action":"closed","pull_request":{"node_id":%q,"merged":true,`+
			`"merged_at":%q,"closed_at":%q,"head":{"sha":%q}}}`, repo, nodeID, at(40), at(40), headSHA)},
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

// recordOrder sends the deliveries at the given indexes, in that order.
func recordOrder(t *testing.T, consumer *recorder.Recorder, deliveries [][2]string, order ...int) {
	t.Helper()

	for _, index := range order {
		delivery := deliveries[index]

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
	deliveries := headDeliveries(0)

	// A replay of every delivery must not record a second time.
	recordOrder(t, consumer, deliveries, 0, 1, 2, 3, 0, 1, 2, 3)

	want := map[string][2]float64{stageResult: {1, 600}, stageApproval: {1, 1500}, stageMerge: {1, 2400}}

	if got := headSeconds(t, reader); !maps.Equal(got, want) {
		t.Fatalf("recorded %v, want %v", got, want)
	}

	for stage := range want {
		line := fmt.Sprintf(`"msg":%q,"repository":%q,"head_sha":%q,"stage":%q`,
			headTimingLog, repositoryName, headSHA, stage)
		if strings.Count(logs.String(), line) != 1 {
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
		{"non-push PR event", "", `"synchronize"`, `"labeled"`, 0, 0},
		{"review is not an approval", stageApproval, "APPROVED", "COMMENTED", 2, 2},
		{"check is not the conclusion", stageResult, `"name":"conclusion"`, `"name":"build"`, 1, 2},
		{"closed without a merge", stageMerge, `"merged":true`, `"merged":false`, 3, 2},
		{"result before the push", stageResult, at(10), at(-5), 1, 2},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			consumer, reader := newRecorder(t)

			deliveries := headDeliveries(0)
			deliveries[test.index][1] = strings.Replace(deliveries[test.index][1], test.old, test.replacement, 1)

			recordOrder(t, consumer, deliveries, 0, 1, 2, 3)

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
	ledger.prs[repositoryName+"\x00"+headSHA] = store.ReviewPR{
		ReadyAt:   time.Time{},
		UpdatedAt: clockNow().Add(-72 * time.Hour),
	}
	consumer, reader := newRecorderWith(t, ledger)

	deliveries := headDeliveries(0)
	deliveries[2][1] = strings.Replace(deliveries[2][1], at(25), at(-44*60), 1)
	recordOrder(t, consumer, deliveries, 2)

	if got := headSeconds(t, reader); len(got) != 0 {
		t.Fatalf("recorded a milestone older than a day: %v", got)
	}
}

func TestRecordHeadTimingBeforePush(t *testing.T) {
	t.Parallel()

	all := map[string][2]float64{stageResult: {1, 600}, stageApproval: {1, 1500}, stageMerge: {1, 2400}}

	for _, test := range []struct {
		want          map[string][2]float64
		name          string
		before, after []int
		pushMinute    int
	}{
		{map[string][2]float64{stageResult: {1, 600}}, "result", []int{1}, []int{0}, 0},
		{map[string][2]float64{stageApproval: {1, 1500}}, "approval", []int{2}, []int{0}, 0},
		{map[string][2]float64{stageMerge: {1, 2400}}, "merge", []int{3}, []int{0}, 0},
		{all, "all stages", []int{3, 2, 1}, []int{0}, 0},
		{all, "replays and a later approval", []int{3, 2, 1, 1, 2, 3, 4}, []int{0, 0, 1, 2, 3, 0}, 0},
		{nil, "result timestamp predates the push", []int{1}, []int{0}, 15},
		{nil, "push never arrives", []int{1, 2, 3}, nil, 0},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			consumer, reader := newRecorder(t)
			deliveries := headDeliveries(test.pushMinute)
			laterApproval := deliveries[2]
			laterApproval[1] = strings.Replace(laterApproval[1], at(25), at(35), 1)
			deliveries = append(deliveries, laterApproval)

			recordOrder(t, consumer, deliveries, test.before...)

			if got := headSeconds(t, reader); len(got) != 0 {
				t.Fatalf("recorded before the push: %v", got)
			}

			recordOrder(t, consumer, deliveries, test.after...)

			if got := headSeconds(t, reader); !maps.Equal(got, test.want) {
				t.Fatalf("recorded %v, want %v", got, test.want)
			}
		})
	}
}

func TestRecordHeadTimingPendingStoreError(t *testing.T) {
	t.Parallel()

	consumer, _ := newRecorderWith(t, newLedger(func(l *fakeLedger) { l.putErr = errPut }))
	delivery := headDeliveries(0)[1]

	err := consumer.Record(t.Context(), delivery[0], []byte(delivery[1]))
	if !errors.Is(err, errPut) {
		t.Fatalf("error = %v, want %v", err, errPut)
	}
}
