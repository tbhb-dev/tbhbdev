// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package ids_test

import (
	"testing"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/ids"
)

func TestPRWorkflowID(t *testing.T) {
	t.Parallel()

	const (
		repository = "tbhb-dev/tbhbdev"
		number     = 34
	)

	workflowID := ids.PR(repository, number)
	if workflowID != "pr/tbhb-dev/tbhbdev/34" || workflowID != ids.PR(repository, number) {
		t.Fatalf("unstable PR workflow ID: %q", workflowID)
	}

	if workflowID == ids.PR("example/widgets", number) || workflowID == ids.PR(repository, number+1) {
		t.Fatalf("PR workflow ID %q collides across repositories or numbers", workflowID)
	}
}

func TestPRReceiptID(t *testing.T) {
	t.Parallel()

	const workflowID = "pr/tbhb-dev/tbhbdev/34"

	receiptID := ids.PRReceipt(workflowID, "run-1")
	if receiptID != workflowID+"/receipt/run-1" || receiptID != ids.PRReceipt(workflowID, "run-1") {
		t.Fatalf("unstable PR receipt ID: %q", receiptID)
	}

	if receiptID == ids.PRReceipt(workflowID, "run-2") ||
		receiptID == ids.PRReceipt("pr/tbhb-dev/tbhbdev/35", "run-1") {
		t.Fatalf("PR receipt ID %q collides across executions", receiptID)
	}
}
