// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package ids builds stable identifiers for workflow boundaries.
package ids

import (
	"strconv"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/contracts"
)

// PR builds the dispatcher workflow ID from a GitHub owner/repo and PR number.
func PR(repository string, number int64) contracts.PRWorkflowID {
	return contracts.PRWorkflowID("pr/" + repository + "/" + strconv.FormatInt(number, 10))
}

// PRReceipt builds the receipt ID from the workflow ID and its Temporal run ID.
func PRReceipt(workflowID contracts.PRWorkflowID, runID string) contracts.PRReceiptID {
	return contracts.PRReceiptID(string(workflowID) + "/receipt/" + runID)
}
