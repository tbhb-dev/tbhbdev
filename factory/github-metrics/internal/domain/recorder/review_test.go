// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package recorder_test

import (
	"bytes"
	"errors"
	"log/slog"
	"slices"
	"strings"
	"testing"
	"time"

	"go.opentelemetry.io/otel/sdk/metric/metricdata"

	sdkmetric "go.opentelemetry.io/otel/sdk/metric"

	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/adapters/store"
	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/domain/recorder"
	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/domain/review"
)

const (
	reviewsMetric, reviewFindingsMetric  = "github.pr.reviews", "github.pr.review.findings"
	firstReviewsMetric, reviewNodeID     = "github.pr.review.first_reviews", "PRR_1"
	reviewLoggedMsg, reviewUnitLabel     = "review recorded", "{review}"
	reviewStateKey, reviewFindingsKey    = "state", "findings"
	approvedState, changesRequestedState = "approved", "changes_requested"
	findingsUnparsed                     = "unparsed"
	sampleReviewSeries                   = "findings=some,repository=example/widgets,state=changes_requested"
	firstReviewSeries                    = "repository=example/widgets,state=changes_requested"
	sampleReviewBody                     = "## Summary\n\nLooks solid.\n\n## Findings\n\n" +
		"- F1: P1 correctness secret finding in path/to/file.go:42\n- F2: P2 design note\n\n" +
		"## Verification\n\nRan tests.\n\nGenerated-by: LLM harness=codex:1.0;model=secret-model;effort=high\n"
)

func sampleReview() recorder.Review {
	var rev recorder.Review

	rev.Repository, rev.PRNodeID, rev.ReviewNodeID = repositoryName, nodeID, reviewNodeID
	rev.ReviewID, rev.State, rev.SubmittedAt = 99, changesRequestedState, clockNow().Add(-time.Hour)
	rev.Author, rev.PRAuthor, rev.Result = "reviewer-bot", "author-bot", review.Parse(sampleReviewBody)

	return rev
}

func metricUnits(t *testing.T, reader *sdkmetric.ManualReader) map[string]string {
	t.Helper()

	var data metricdata.ResourceMetrics

	err := reader.Collect(t.Context(), &data)
	if err != nil {
		t.Fatal(err)
	}

	units := make(map[string]string)

	for _, scope := range data.ScopeMetrics {
		for _, measurement := range scope.Metrics {
			units[measurement.Name] = measurement.Unit
		}
	}

	return units
}

type reviewCounterCase struct {
	name, state, body, findings, reason, harness, model, effort string
	wantFirst                                                   recorder.Result
	wantP1, wantP2, wantFindingSeries                           int
}

func TestRecordReviewCountersAndLog(t *testing.T) {
	t.Parallel()

	for _, test := range []reviewCounterCase{
		{
			"parsed some", "CHANGES_REQUESTED", sampleReviewBody, "some", "",
			"codex:1.0", "secret-model", "high", recorder.ResultRecorded, 1, 1, 20,
		},
		{
			"parsed none", approvedState, "## Summary\n\nOK.\n\n## Verification\n\nTests.\n",
			"none", "no_trailer", "", "", "", "", 0, 0, 20,
		},
		{findingsUnparsed, approvedState, "LGTM!", findingsUnparsed, "no_sections", "", "", "", "", 0, 0, 0},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()
			checkReviewCounterCase(t, test)
		})
	}
}

func checkReviewCounterCase(t *testing.T, test reviewCounterCase) {
	t.Helper()

	var logs bytes.Buffer

	consumer, reader := newRecorderWithLogger(t, newLedger(nil), slog.New(slog.NewJSONHandler(&logs, nil)))
	repairFirst, rev := test.wantFirst != "", sampleReview()
	rev.State, rev.Result, rev.Repair, rev.FirstReview = test.state, review.Parse(test.body), repairFirst, repairFirst

	out, err := consumer.RecordReview(t.Context(), rev)
	if err != nil || out != (recorder.ReviewOutcome{Review: recorder.ResultRecorded, FirstReview: test.wantFirst}) {
		t.Fatalf("RecordReview = %v, %v", out, err)
	}

	units, counters, state := metricUnits(t, reader), collectCounters(t, reader), strings.ToLower(test.state)
	series := "findings=" + test.findings + ",repository=example/widgets,state=" + state

	if units[reviewsMetric] != reviewUnitLabel || counters[reviewsMetric][series] != 1 ||
		len(counters[reviewFindingsMetric]) != test.wantFindingSeries ||
		(repairFirst && (units[firstReviewsMetric] != reviewUnitLabel || units[reviewFindingsMetric] != "{finding}" ||
			counters[firstReviewsMetric][firstReviewSeries] != 1 ||
			counters[reviewFindingsMetric]["kind=correctness,priority=p1,repository=example/widgets"] != 1 ||
			counters[reviewFindingsMetric]["kind=design,priority=p2,repository=example/widgets"] != 1 ||
			counters[reviewFindingsMetric]["kind=security,priority=p0,repository=example/widgets"] != 0)) {
		t.Fatalf("units=%v counters=%v", units, counters)
	}

	wantLog := map[string]any{
		repositoryKey: repositoryName, "review_id": float64(99), reviewStateKey: state,
		reviewFindingsKey: test.findings, "p0": float64(0), "p1": float64(test.wantP1),
		"p2": float64(test.wantP2), "p3": float64(0), "harness": test.harness,
		"model": test.model, "effort": test.effort,
	}
	if test.reason != "" {
		wantLog["parse_reason"] = test.reason
	}

	assertJobLog(t, &logs, reviewLoggedMsg, wantLog)
}

func TestRecordReviewGatesAndRules(t *testing.T) {
	t.Parallel()

	emptyOut := recorder.ReviewOutcome{Review: "", FirstReview: ""}
	tooOldOut := recorder.ReviewOutcome{Review: recorder.ResultTooOld, FirstReview: ""}

	for _, test := range []struct {
		name       string
		adjust     func(*recorder.Review)
		prepare    func(*fakeLedger)
		wantErr    error
		wantOut    recorder.ReviewOutcome
		wantClaims int
	}{
		{"empty body", func(item *recorder.Review) { item.EmptyBody = true }, nil, nil, emptyOut, 0},
		{"pr author", func(item *recorder.Review) { item.Author = "Author-Bot" }, nil, nil, emptyOut, 0},
		{"pending", func(item *recorder.Review) { item.State = "PENDING" }, nil, nil, emptyOut, 0},
		{"too old age", func(item *recorder.Review) {
			item.Repair, item.SubmittedAt = true, clockNow().Add(-25*time.Hour)
		}, func(ledger *fakeLedger) { ledger.floorErr = errFloor }, nil, tooOldOut, 1},
		{"too old created", func(item *recorder.Review) { item.Repair = true }, func(ledger *fakeLedger) {
			ledger.created, ledger.floorErr = clockNow().Add(-30*time.Minute), errFloor
		}, nil, tooOldOut, 1},
		{"claim error", nil, func(ledger *fakeLedger) { ledger.claimErr = errClaim }, errClaim, emptyOut, 0},
		{"floor error", func(item *recorder.Review) { item.Repair = true }, func(ledger *fakeLedger) {
			ledger.floorErr = errFloor
		}, errFloor, emptyOut, 0},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			var logs bytes.Buffer

			ledger, rev := newLedger(test.prepare), sampleReview()
			if test.adjust != nil {
				test.adjust(&rev)
			}

			consumer, reader := newRecorderWithLogger(t, ledger, slog.New(slog.NewJSONHandler(&logs, nil)))

			out, err := consumer.RecordReview(t.Context(), rev)
			if !errors.Is(err, test.wantErr) || out != test.wantOut ||
				len(ledger.claims) != test.wantClaims || logs.Len() != 0 ||
				collectCounters(t, reader)[reviewsMetric] != nil {
				t.Fatalf("out=%v err=%v claims=%v logs=%s", out, err, ledger.claims, &logs)
			}
		})
	}
}

func TestRecordReviewOrdersAndPreFloor(t *testing.T) {
	t.Parallel()

	for _, test := range []struct {
		name        string
		repairFirst bool
	}{{"webhook then repair", false}, {"repair then webhook", true}} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()
			checkReviewOrder(t, test.repairFirst)
		})
	}

	t.Run("pre-floor repair leaves claim open", func(t *testing.T) {
		t.Parallel()

		ledger := newLedger(nil)
		consumer, reader := newRecorderWith(t, ledger)
		rev := sampleReview()
		rev.Repair, rev.FirstReview, rev.SubmittedAt = true, true, ledger.floor.Add(-time.Minute)

		out, err := consumer.RecordReview(t.Context(), rev)
		wantPre := recorder.ReviewOutcome{Review: recorder.ResultPreFloor, FirstReview: recorder.ResultPreFloor}

		if err != nil || out != wantPre || len(ledger.claims) != 0 {
			t.Fatalf("pre-floor = %v, %v, claims %v", out, err, ledger.claims)
		}

		rev.Repair, rev.FirstReview = false, false

		hookOut, err := consumer.RecordReview(t.Context(), rev)
		if err != nil || hookOut.Review != recorder.ResultRecorded ||
			collectCounters(t, reader)[reviewsMetric][sampleReviewSeries] != 1 {
			t.Fatalf("webhook after pre-floor = %v, %v", hookOut, err)
		}
	})
}

func TestRecordReviewPlainClaimIgnoresOwner(t *testing.T) {
	t.Parallel()

	ledger := newLedger(nil)
	consumer, reader := newRecorderWith(t, ledger)
	owned := store.WithOwner(t.Context(), 7)

	first, err1 := consumer.RecordReview(owned, sampleReview())
	second, err2 := consumer.RecordReview(owned, sampleReview())

	if err1 != nil || err2 != nil || first.Review != recorder.ResultRecorded ||
		second.Review != recorder.ResultAlreadyCounted || len(ledger.owners) != 0 ||
		collectCounters(t, reader)[reviewsMetric][sampleReviewSeries] != 1 {
		t.Fatalf("first=(%v,%v) second=(%v,%v) owners=%v", first, err1, second, err2, ledger.owners)
	}
}

func checkReviewOrder(t *testing.T, repairFirst bool) {
	t.Helper()

	var logs bytes.Buffer

	ledger := newLedger(nil)
	consumer, reader := newRecorderWithLogger(t, ledger, slog.New(slog.NewJSONHandler(&logs, nil)))
	ledger.onClaim = func() {
		if len(ledger.claims) == 0 && (collectCounters(t, reader)[reviewsMetric] != nil || logs.Len() != 0) {
			t.Error("recorded review before claim")
		}
	}

	first, second := sampleReview(), sampleReview()
	second.Repair, second.FirstReview = true, true

	if repairFirst {
		first, second = second, first
	}

	out1, err1 := consumer.RecordReview(t.Context(), first)
	out2, err2 := consumer.RecordReview(t.Context(), second)

	if err1 != nil || err2 != nil || out1.Review != recorder.ResultRecorded ||
		out2.Review != recorder.ResultAlreadyCounted ||
		collectCounters(t, reader)[reviewsMetric][sampleReviewSeries] != 1 ||
		collectCounters(t, reader)[firstReviewsMetric][firstReviewSeries] != 1 ||
		len(strings.Split(strings.TrimSpace(logs.String()), "\n")) != 1 {
		t.Fatalf("first=(%v,%v) second=(%v,%v) logs=%s", out1, err1, out2, err2, &logs)
	}
}

func TestRecordReviewNoBodyTextInAttributes(t *testing.T) {
	t.Parallel()

	var logs bytes.Buffer

	consumer, reader := newRecorderWithLogger(t, newLedger(nil), slog.New(slog.NewJSONHandler(&logs, nil)))
	rev := sampleReview()
	rev.Repair, rev.FirstReview = true, true

	_, err := consumer.RecordReview(t.Context(), rev)
	if err != nil {
		t.Fatal(err)
	}

	allowed := map[string][]string{
		repositoryKey:     {repositoryName},
		reviewStateKey:    {approvedState, changesRequestedState, "commented", "dismissed"},
		reviewFindingsKey: {"none", "some", findingsUnparsed},
		"priority":        {"p0", "p1", "p2", "p3"},
		"kind":            {"correctness", "security", "design", "test", "docs"},
		reasonKey:         {"empty_event", "bad_body", "no_node_id"},
	}

	for name, series := range collectCounters(t, reader) {
		for labelSet := range series {
			for pair := range strings.SplitSeq(labelSet, ",") {
				key, val, _ := strings.Cut(pair, "=")
				if !slices.Contains(allowed[key], val) {
					t.Fatalf("%s: disallowed attribute %s=%q", name, key, val)
				}
			}
		}
	}

	for _, forbidden := range []string{"secret finding", "path/to/file.go", "reviewer-bot", "author-bot"} {
		if strings.Contains(logs.String(), forbidden) {
			t.Fatalf("log leaked %q: %s", forbidden, &logs)
		}
	}
}
