// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package report

import (
	"cmp"
	"fmt"
	"maps"
	"slices"
	"time"
)

const mergePeriod = 24 * time.Hour

// MergeKey identifies the repository, pull request, and head from a terminal receipt.
type MergeKey struct {
	Repository string `json:"repository"`
	HeadSHA    string `json:"headSha"`
	Number     int64  `json:"number"`
}

// MergeWindow compares distinct complete keys in the half-open interval [Start, End).
type MergeWindow struct {
	Start        time.Time  `json:"start,omitzero"`
	End          time.Time  `json:"end,omitzero"`
	LoopOnly     []MergeKey `json:"loopOnly"`
	WorkflowOnly []MergeKey `json:"workflowOnly"`
	Matched      int        `json:"matched"`
}

type mergeSource uint8

const (
	sourceLoop mergeSource = 1 << iota
	sourceWorkflow
)

func (c *collector) compareMerges(events map[string]Event) MergeWindow {
	var window MergeWindow

	if c.asOf.IsZero() {
		c.unknown("missing_as_of", "missing_as_of:merge_window")

		return window
	}

	window.Start, window.End = c.asOf.Add(-mergePeriod), c.asOf
	keys := make(map[MergeKey]mergeSource)
	sources := map[string]mergeSource{EngineLoop: sourceLoop, EngineWorkflow: sourceWorkflow}

	for eventID, event := range events {
		key, mergedAt := event.MergeKey, event.MergedAt

		source := sources[event.Engine]
		switch {
		case !mergedAt.IsZero() && (mergedAt.Before(window.Start) || !mergedAt.Before(window.End)):
			// Evidence outside the comparison window.
		case source == 0, mergedAt.IsZero(), key.Repository == "", key.Number <= 0, key.HeadSHA == "":
			c.unknown("incomplete_merge", "incomplete_merge:"+eventID)
		default:
			keys[key] |= source
		}
	}

	ordered := slices.SortedFunc(maps.Keys(keys), func(a, b MergeKey) int {
		if a.Repository != b.Repository {
			return cmp.Compare(a.Repository, b.Repository)
		}

		return cmp.Or(cmp.Compare(a.Number, b.Number), cmp.Compare(a.HeadSHA, b.HeadSHA))
	})
	for _, key := range ordered {
		mergeID := fmt.Sprintf("%s#%d@%s", key.Repository, key.Number, key.HeadSHA)
		switch keys[key] {
		case sourceLoop:
			window.LoopOnly = append(window.LoopOnly, key)

			c.discrepancy("unmatched_merge", mergeID, EngineLoop+" only")
		case sourceWorkflow:
			window.WorkflowOnly = append(window.WorkflowOnly, key)

			c.discrepancy("unmatched_merge", mergeID, EngineWorkflow+" only")
		case sourceLoop | sourceWorkflow:
			window.Matched++
		}
	}

	return window
}
