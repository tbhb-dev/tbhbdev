// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package contracts holds the payload schemas recorded in Temporal histories.
package contracts

import (
	"encoding/json/v2"
	"fmt"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/events"
)

// PRID identifies a pull request within a GitHub repository.
type PRID struct {
	Repository string `json:"repository"`
	Number     int64  `json:"number"`
}

// PRWorkflowID addresses the workflow across runs of the same pull request.
type PRWorkflowID string

// PRReceiptID identifies the terminal receipt of one workflow run.
type PRReceiptID string

// Wake names are part of the workflow history. Each name has one payload schema.
const (
	PROpened          = "pr_opened"           // PRIntake
	PRSynchronized    = "pr_synchronized"     // PRHeadChanged
	PRCICompleted     = "pr_ci_completed"     // PRCIResult
	PRReviewSubmitted = "pr_review_submitted" // PRReview
	PRClosed          = "pr_closed"           // PRClosure
)

// PRIntake is the dispatcher's bounded routing projection for a PR start.
type PRIntake struct {
	Fields        map[string]string `json:"fields"`
	Provider      string            `json:"provider"`
	Event         events.Name       `json:"event"`
	Delivery      string            `json:"delivery"`
	Repository    string            `json:"repository"`
	ReceivedAt    string            `json:"receivedAt"`
	Rule          string            `json:"rule"`
	FieldsDropped []string          `json:"fieldsDropped"`
	Seq           uint64            `json:"seq"`
}

// UnmarshalJSON accepts both the dispatcher's snake-case keys and this contract's camel-case keys.
func (intake *PRIntake) UnmarshalJSON(data []byte) error {
	type payload PRIntake

	err := json.Unmarshal(data, (*payload)(intake), json.MatchCaseInsensitiveNames(true))
	if err != nil {
		return fmt.Errorf("decode PR intake: %w", err)
	}

	return nil
}

// PRHeadChanged records the head after a synchronize delivery.
type PRHeadChanged struct {
	Delivery string `json:"delivery"`
	HeadSHA  string `json:"headSha"`
	PR       PRID   `json:"pr"`
}

// PRCIResult records the conclusion for the head that CI checked.
type PRCIResult struct {
	Delivery   string `json:"delivery"`
	HeadSHA    string `json:"headSha"`
	Conclusion string `json:"conclusion"`
	PR         PRID   `json:"pr"`
}

// PRReview records a review and the commit that was reviewed.
type PRReview struct {
	Delivery string `json:"delivery"`
	HeadSHA  string `json:"headSha"`
	State    string `json:"state"`
	PR       PRID   `json:"pr"`
	ReviewID int64  `json:"reviewId"`
}

// PRClosure records whether a closed pull request merged.
type PRClosure struct {
	Delivery string `json:"delivery"`
	HeadSHA  string `json:"headSha"`
	PR       PRID   `json:"pr"`
	Merged   bool   `json:"merged"`
}

// PROutcome describes how the workflow ended.
type PROutcome string

// Terminal outcomes recorded in a PREnd receipt.
const (
	PRMerged    PROutcome = "merged"
	PRAbandoned PROutcome = "closed"
	PREscalated PROutcome = "escalated"
)

// PREnd is the terminal receipt of a PR workflow run.
type PREnd struct {
	ReceiptID PRReceiptID `json:"receiptId"`
	HeadSHA   string      `json:"headSha"`
	Outcome   PROutcome   `json:"outcome"`
	PR        PRID        `json:"pr"`
}
