// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package redelivery_test

import (
	"context"
	"errors"
	"slices"
	"testing"
	"time"

	"go.tbhb.dev/tbhbdev/factory/events/internal/domain/redelivery"
)

var errBoom = errors.New("boom")

// clock is the time of every pass.
func clock() time.Time { return time.Date(2026, 12, 11, 12, 0, 0, 0, time.UTC) }

// fake is a GitHub port that serves its pages newest first.
type fake struct {
	listErr   error
	failWith  map[int64]error
	pages     [][]redelivery.Delivery
	requested []int64
	listed    int
}

func newFake(pages ...[]redelivery.Delivery) *fake {
	return &fake{listErr: nil, failWith: map[int64]error{}, pages: pages, requested: nil, listed: 0}
}

func (f *fake) List(_ context.Context, cursor string) (redelivery.Page, error) {
	index := 0
	if cursor != "" {
		index = int(cursor[0] - '0')
	}

	f.listed++

	if f.listErr != nil {
		return redelivery.Page{Next: "", Deliveries: nil}, f.listErr
	}

	next := ""
	if index+1 < len(f.pages) {
		next = string(rune('0' + index + 1))
	}

	return redelivery.Page{Next: next, Deliveries: f.pages[index]}, nil
}

func (f *fake) Redeliver(_ context.Context, id int64) error {
	f.requested = append(f.requested, id)

	return f.failWith[id]
}

type store struct {
	id    int64
	saved int
}

func newStore(id int64) *store { return &store{id: id, saved: 0} }

func (s *store) Load(context.Context) (int64, error) { return s.id, nil }

func (s *store) Save(_ context.Context, id int64) error {
	s.id = id
	s.saved++

	return nil
}

// delivery makes a delivery that arrived a few seconds before the pass, later
// for a higher ID.
func delivery(id int64, status int) redelivery.Delivery {
	return redelivery.Delivery{
		ID:          id,
		DeliveredAt: clock().Add(-time.Duration(1000-id) * time.Second),
		StatusCode:  status,
	}
}

// failed makes one page of failed deliveries, from 990 down to oldest.
func failed(oldest int64) []redelivery.Delivery {
	var page []redelivery.Delivery

	for id := int64(990); id >= oldest; id-- {
		page = append(page, delivery(id, 502))
	}

	return page
}

// mustPass runs a pass that must not fail.
func mustPass(t *testing.T, github redelivery.GitHub, checkpoint redelivery.Checkpoint) redelivery.Result {
	t.Helper()

	result, err := redelivery.Pass(t.Context(), github, checkpoint, clock())
	if err != nil {
		t.Fatal(err)
	}

	return result
}

func TestPassRedeliversOnlyNon2xx(t *testing.T) {
	t.Parallel()

	github := newFake([]redelivery.Delivery{
		delivery(990, 200), delivery(989, 502), delivery(988, 204), delivery(987, 0),
		delivery(986, 299), delivery(985, 404), delivery(984, 301),
	})
	checkpoint := newStore(0)

	result := mustPass(t, github, checkpoint)

	if want := []int64{984, 985, 987, 989}; !slices.Equal(github.requested, want) {
		t.Fatalf("requested %v, want %v", github.requested, want)
	}

	if result.Redelivered != 4 || checkpoint.id != 990 {
		t.Fatalf("redelivered %d, checkpoint %d", result.Redelivered, checkpoint.id)
	}
}

func TestPassLookbackAndCheckpoint(t *testing.T) {
	t.Parallel()

	old := redelivery.Delivery{ID: 5, DeliveredAt: clock().Add(-redelivery.Lookback - time.Second), StatusCode: 500}
	oldest := []redelivery.Delivery{delivery(4, 500)}

	for name, scenario := range map[string]struct {
		checkpoint *store
		pages      [][]redelivery.Delivery
	}{
		"lookback":   {newStore(0), [][]redelivery.Delivery{{delivery(990, 500), old}, oldest}},
		"checkpoint": {newStore(980), [][]redelivery.Delivery{{delivery(990, 500), delivery(980, 500)}, oldest}},
	} {
		github := newFake(scenario.pages...)

		mustPass(t, github, scenario.checkpoint)

		if !slices.Equal(github.requested, []int64{990}) || github.listed != 1 {
			t.Fatalf("%s: requested %v, pages %d", name, github.requested, github.listed)
		}
	}
}

func TestPassListsEveryPageBackToTheCheckpoint(t *testing.T) {
	t.Parallel()

	pages := make([][]redelivery.Delivery, 0, 12)

	for offset := range int64(12) {
		status := 200
		if offset == 11 {
			status = 502
		}

		pages = append(pages, []redelivery.Delivery{delivery(990-offset, status)})
	}

	github := newFake(pages...)
	checkpoint := newStore(0)

	mustPass(t, github, checkpoint)

	if github.listed != len(pages) || !slices.Equal(github.requested, []int64{979}) || checkpoint.id != 990 {
		t.Fatalf("pages %d, requested %v, checkpoint %d", github.listed, github.requested, checkpoint.id)
	}
}

func TestPassRedeliveryBound(t *testing.T) {
	t.Parallel()

	github := newFake(failed(960))
	checkpoint := newStore(0)

	result := mustPass(t, github, checkpoint)

	if len(github.requested) != redelivery.MaxRedeliveries || result.Redelivered != redelivery.MaxRedeliveries ||
		checkpoint.id != 979 {
		t.Fatalf("requested %d, checkpoint %d", len(github.requested), checkpoint.id)
	}

	github.requested = nil

	mustPass(t, github, checkpoint)

	if want := []int64{980, 981, 982, 983, 984, 985, 986, 987, 988, 989, 990}; !slices.Equal(github.requested, want) {
		t.Fatalf("next pass requested %v, want %v", github.requested, want)
	}
}

func TestPassFailureKeepsCheckpoint(t *testing.T) {
	t.Parallel()

	listing := newFake()
	listing.listErr = errBoom

	redeliver := newFake(failed(988))
	redeliver.failWith[989] = errBoom

	for name, github := range map[string]*fake{"listing": listing, "redelivery": redeliver} {
		checkpoint := newStore(7)

		_, err := redelivery.Pass(t.Context(), github, checkpoint, clock())
		if !errors.Is(err, errBoom) || checkpoint.id != 7 || checkpoint.saved != 0 {
			t.Fatalf("%s: error %v, checkpoint %d saved %d times", name, err, checkpoint.id, checkpoint.saved)
		}
	}
}

func TestPassStopsWhenTheBudgetSaysSo(t *testing.T) {
	t.Parallel()

	github := newFake(failed(988))
	github.failWith[989] = redelivery.ErrStopped
	checkpoint := newStore(0)

	mustPass(t, github, checkpoint)

	if !slices.Equal(github.requested, []int64{988, 989}) || checkpoint.id != 988 {
		t.Fatalf("requested %v, checkpoint %d", github.requested, checkpoint.id)
	}

	github = newFake()
	github.listErr = redelivery.ErrStopped
	checkpoint = newStore(3)

	_, err := redelivery.Pass(t.Context(), github, checkpoint, clock())
	if err != nil || checkpoint.saved != 0 {
		t.Fatalf("stopped listing: error %v, saved %d", err, checkpoint.saved)
	}
}

func TestPassStopBetweenPagesKeepsCheckpoint(t *testing.T) {
	t.Parallel()

	github := &stopAfterFirstPage{fake: newFake(
		[]redelivery.Delivery{delivery(990, 200)},
		[]redelivery.Delivery{delivery(985, 502)},
	)}
	checkpoint := newStore(0)

	mustPass(t, github, checkpoint)

	if len(github.requested) != 0 || checkpoint.saved != 0 || checkpoint.id != 0 {
		t.Fatalf("requested %v, checkpoint %d saved %d times", github.requested, checkpoint.id, checkpoint.saved)
	}
}

// stopAfterFirstPage answers the first page, then stops the budget.
type stopAfterFirstPage struct {
	*fake
}

func (s *stopAfterFirstPage) List(ctx context.Context, cursor string) (redelivery.Page, error) {
	if cursor != "" {
		return redelivery.Page{Next: "", Deliveries: nil}, redelivery.ErrStopped
	}

	return s.fake.List(ctx, cursor)
}

func TestPassDoesNotRetryTooLarge(t *testing.T) {
	t.Parallel()

	github := newFake(failed(988))
	github.failWith[989] = redelivery.ErrTooLarge
	checkpoint := newStore(0)

	result := mustPass(t, github, checkpoint)

	if !slices.Equal(result.TooLarge, []int64{989}) || result.Redelivered != 2 || checkpoint.id != 990 {
		t.Fatalf("result %+v, checkpoint %d", result, checkpoint.id)
	}
}
