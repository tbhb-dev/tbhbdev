// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package recorder

import (
	"context"
	"fmt"
	"strings"
	"time"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/metric"

	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/domain/review"
)

// ReviewOutcome holds the result for each milestone of a review. A milestone
// the review does not have, or cannot record, keeps an empty result.
type ReviewOutcome struct{ Review, FirstReview Result }

// Review is a pull request review from a submitted webhook or a repair read.
type Review struct {
	SubmittedAt                                                 time.Time
	Repository, PRNodeID, ReviewNodeID, State, Author, PRAuthor string
	Result                                                      review.Result
	ReviewID                                                    int64
	Repair, FirstReview, EmptyBody                              bool
}

type reviewInstruments struct {
	reviews, findings, firstReviews metric.Int64Counter
}

func (r *Recorder) setupReviewInstruments(meter metric.Meter) error {
	for _, counter := range []struct {
		target     *metric.Int64Counter
		name, unit string
	}{
		{&r.review.reviews, "github.pr.reviews", "{review}"},
		{&r.review.findings, "github.pr.review.findings", "{finding}"},
		{&r.review.firstReviews, "github.pr.review.first_reviews", "{review}"},
	} {
		instrument, err := meter.Int64Counter(counter.name, metric.WithUnit(counter.unit))
		if err != nil {
			return fmt.Errorf("create %s counter: %w", counter.name, err)
		}

		*counter.target = instrument
	}

	return nil
}

// RecordReview counts a submitted review, its findings, and the repair-only
// first-review milestone once each after claiming their keys.
func (r *Recorder) RecordReview(ctx context.Context, rev Review) (ReviewOutcome, error) {
	var out ReviewOutcome

	state, ok := normalizeReviewState(rev.State)
	if !ok || rev.EmptyBody || rev.ReviewNodeID == "" || rev.SubmittedAt.IsZero() ||
		(rev.Author != "" && strings.EqualFold(rev.Author, rev.PRAuthor)) {
		return out, nil
	}

	repo := attribute.String("repository", rev.Repository)

	var err error

	out.Review, err = r.claimReview(
		rev.ReviewNodeID, "review", rev.SubmittedAt, rev.Repair,
		func() { r.observeReview(ctx, repo, state, rev) },
	)
	if err != nil || !rev.Repair || !rev.FirstReview || rev.PRNodeID == "" {
		return out, err
	}

	out.FirstReview, err = r.claimReview(
		rev.PRNodeID, "first_review", rev.SubmittedAt, true,
		func() {
			r.review.firstReviews.Add(ctx, 1, metric.WithAttributes(repo, attribute.String("state", state)))
		},
	)

	return out, err
}

func (r *Recorder) checkEligibility(when time.Time, repair bool) (Result, error) {
	if r.now().Sub(when) >= maxAge || !when.After(r.ledger.Created()) {
		return ResultTooOld, nil
	}

	if !repair {
		return "", nil
	}

	floor, err := r.ledger.RepairFloor()
	if err != nil {
		return "", fmt.Errorf("read repair floor: %w", err)
	}

	if !when.After(floor) {
		return ResultPreFloor, nil
	}

	return "", nil
}

func (r *Recorder) claimReview(
	nodeID, name string, when time.Time, repair bool, record func(),
) (Result, error) {
	skip, err := r.checkEligibility(when, repair)
	if err != nil || skip == ResultPreFloor {
		return skip, err
	}

	// Review webhooks bypass RecordReview's queue entry, so no owner exists to
	// tie the claim to: use the plain claim.
	claimed, err := r.ledger.ClaimMilestone(nodeID + "\x00" + name)
	if err != nil {
		return "", fmt.Errorf("claim %s milestone: %w", name, err)
	}

	switch {
	case skip != "":
		return skip, nil
	case !claimed:
		return ResultAlreadyCounted, nil
	}

	record()

	return ResultRecorded, nil
}

func (r *Recorder) observeReview(ctx context.Context, repo attribute.KeyValue, state string, rev Review) {
	priorities := [...]review.Priority{review.PriorityP0, review.PriorityP1, review.PriorityP2, review.PriorityP3}
	kinds := [...]review.Kind{
		review.KindCorrectness, review.KindSecurity, review.KindDesign, review.KindTest, review.KindDocs,
	}

	var byPriority [len(priorities)]int

	findingsClass := "unparsed"
	if rev.Result.Parsed {
		findingsClass = "none"

		for idx, priority := range priorities {
			for _, kind := range kinds {
				count := rev.Result.Counts[review.Key{Priority: priority, Kind: kind}]
				byPriority[idx] += count

				if count > 0 {
					findingsClass = "some"
				}

				r.review.findings.Add(ctx, int64(count), metric.WithAttributes(
					repo, attribute.String("priority", string(priority)), attribute.String("kind", string(kind)),
				))
			}
		}
	}

	r.review.reviews.Add(ctx, 1, metric.WithAttributes(
		repo, attribute.String("state", state), attribute.String("findings", findingsClass),
	))

	fields := []any{"repository", rev.Repository, "review_id", rev.ReviewID, "state", state, "findings", findingsClass}
	if rev.Result.Reason != review.ReasonNone {
		fields = append(fields, "parse_reason", string(rev.Result.Reason))
	}

	fields = append(fields,
		"p0", byPriority[0], "p1", byPriority[1], "p2", byPriority[2], "p3", byPriority[3],
		"harness", cleanText(rev.Result.Harness, logTextLimit), "model", cleanText(rev.Result.Model, logTextLimit),
		"effort", cleanText(rev.Result.Effort, logTextLimit),
	)
	r.log.InfoContext(ctx, "review recorded", fields...)
}

func normalizeReviewState(state string) (string, bool) {
	switch normalized := strings.ToLower(state); normalized {
	case "approved", "changes_requested", "commented", "dismissed":
		return normalized, true
	default:
		return "", false
	}
}
