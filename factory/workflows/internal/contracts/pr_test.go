// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package contracts_test

import (
	"encoding/json"
	"testing"

	"github.com/stretchr/testify/require"
	"go.temporal.io/sdk/converter"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/contracts"
)

const (
	headSHA    = "d4b3c22e94a598f1c590df2dd6586d1dbb9ad494"
	repository = "example/widgets"
)

func TestPRWakesRoundTrip(t *testing.T) {
	t.Parallel()

	require.Equal(t, []string{
		"pr_opened", "pr_synchronized", "pr_ci_completed", "pr_review_submitted", "pr_closed",
	}, []string{
		contracts.PROpened, contracts.PRSynchronized, contracts.PRCICompleted,
		contracts.PRReviewSubmitted, contracts.PRClosed,
	})

	// The dispatcher sends the bounded routing projection with the start signal.
	wire := json.RawMessage(`{
		"seq":12,"provider":"github","event":"pull_request","delivery":"delivery-1",
		"repository":"` + repository + `","received_at":"2026-12-01T12:00:00Z","rule":"pr-open",
		"fields":{"action":"opened","number":"34","branch":"topic","head_sha":"` + headSHA + `","sender":"octo"},
		"fields_dropped":["causationid"]
	}`)
	dataConverter := converter.GetDefaultDataConverter()
	payload, err := dataConverter.ToPayload(wire)
	require.NoError(t, err)

	var got contracts.PRIntake

	require.NoError(t, dataConverter.FromPayload(payload, &got))
	require.Equal(t, contracts.PRIntake{
		Seq: 12, Provider: "github", Event: "pull_request", Delivery: "delivery-1",
		Repository: repository, ReceivedAt: "2026-12-01T12:00:00Z", Rule: "pr-open",
		Fields: map[string]string{
			"action": "opened", "number": "34", "branch": "topic", "head_sha": headSHA, "sender": "octo",
		},
		FieldsDropped: []string{"causationid"},
	}, got)

	pullRequest := contracts.PRID{Repository: repository, Number: 34}

	roundTrip(t, got, `{
		"seq":12,"provider":"github","event":"pull_request","delivery":"delivery-1",
		"repository":"`+repository+`","receivedAt":"2026-12-01T12:00:00Z","rule":"pr-open",
		"fields":{"action":"opened","number":"34","branch":"topic","head_sha":"`+headSHA+`","sender":"octo"},
		"fieldsDropped":["causationid"]
	}`)
	roundTrip(t, contracts.PRHeadChanged{PR: pullRequest, Delivery: "push-1", HeadSHA: headSHA}, `{
		"pr":{"repository":"example/widgets","number":34},"delivery":"push-1","headSha":"`+headSHA+`"
	}`)
	roundTrip(t, contracts.PRCIResult{PR: pullRequest, Delivery: "ci-2", HeadSHA: headSHA, Conclusion: "success"}, `{
		"pr":{"repository":"example/widgets","number":34},"delivery":"ci-2","headSha":"`+headSHA+`",
		"conclusion":"success"
	}`)
	roundTrip(t, contracts.PRReview{
		PR: pullRequest, Delivery: "review-3", HeadSHA: headSHA, ReviewID: 82, State: "approved",
	}, `{
		"pr":{"repository":"example/widgets","number":34},"delivery":"review-3","headSha":"`+headSHA+`",
		"reviewId":82,"state":"approved"
	}`)
	roundTrip(t, contracts.PRClosure{PR: pullRequest, Delivery: "close-4", HeadSHA: headSHA, Merged: true}, `{
		"pr":{"repository":"example/widgets","number":34},"delivery":"close-4","headSha":"`+headSHA+`","merged":true
	}`)
}

func TestPREndReceiptRoundTrip(t *testing.T) {
	t.Parallel()

	for _, test := range []struct {
		name      string
		outcome   contracts.PROutcome
		wantValue string
	}{
		{name: "merged", outcome: contracts.PRMerged, wantValue: "merged"},
		{name: "abandoned", outcome: contracts.PRAbandoned, wantValue: "closed"},
		{name: "escalated", outcome: contracts.PREscalated, wantValue: "escalated"},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			roundTrip(t, contracts.PREnd{
				PR:        contracts.PRID{Repository: repository, Number: 34},
				ReceiptID: "pr/example/widgets/34/receipt/run-1",
				HeadSHA:   headSHA,
				Outcome:   test.outcome,
			}, `{
				"pr":{"repository":"example/widgets","number":34},"receiptId":"pr/example/widgets/34/receipt/run-1",
				"headSha":"`+headSHA+`","outcome":"`+test.wantValue+`"
			}`)
		})
	}
}

func TestPRWorkflowIDRoundTrip(t *testing.T) {
	t.Parallel()

	roundTrip(t, contracts.PRWorkflowID("pr/example/widgets/34"), `"pr/example/widgets/34"`)
}

func TestPRIntakeRejectsInvalidPayload(t *testing.T) {
	t.Parallel()

	dataConverter := converter.GetDefaultDataConverter()
	payload, err := dataConverter.ToPayload(json.RawMessage(`{"seq":"not-a-number"}`))
	require.NoError(t, err)

	var got contracts.PRIntake

	err = dataConverter.FromPayload(payload, &got)
	require.ErrorContains(t, err, "decode PR intake")
}

func roundTrip[T any](t *testing.T, want T, wantJSON string) {
	t.Helper()

	dataConverter := converter.GetDefaultDataConverter()
	payload, err := dataConverter.ToPayload(want)
	require.NoError(t, err)
	require.Equal(t, "json/plain", string(payload.GetMetadata()["encoding"]))
	require.JSONEq(t, wantJSON, string(payload.GetData()))

	var got T

	require.NoError(t, dataConverter.FromPayload(payload, &got))
	require.Equal(t, want, got)
}
