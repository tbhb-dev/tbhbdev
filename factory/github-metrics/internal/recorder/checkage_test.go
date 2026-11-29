// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package recorder_test

import (
	"fmt"
	"testing"
	"time"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/sdk/metric/metricdata"

	sdkmetric "go.opentelemetry.io/otel/sdk/metric"
)

const (
	inProgressName   = "github.check.in_progress_seconds"
	statusInProgress = "in_progress"
)

func checkRunDelivery(action, status string, id int, startedAt time.Time) []byte {
	return fmt.Appendf(nil,
		`{"repository":{"full_name":"example/widgets"},"action":%q,`+
			`"check_run":{"id":%d,"name":"build","status":%q,"started_at":%q}}`,
		action, id, status, startedAt.Format(time.RFC3339),
	)
}

// inProgressAges returns the in-progress gauge points by check name.
func inProgressAges(t *testing.T, reader *sdkmetric.ManualReader) map[string]float64 {
	t.Helper()

	var data metricdata.ResourceMetrics

	err := reader.Collect(t.Context(), &data)
	if err != nil {
		t.Fatal(err)
	}

	ages := map[string]float64{}

	for _, scope := range data.ScopeMetrics {
		for _, measurement := range scope.Metrics {
			if measurement.Name == inProgressName {
				addAgePoints(t, ages, measurement.Data)
			}
		}
	}

	return ages
}

func addAgePoints(t *testing.T, ages map[string]float64, data metricdata.Aggregation) {
	t.Helper()

	gauge, ok := data.(metricdata.Gauge[float64])
	if !ok {
		t.Fatalf("%s is %T, want a float64 gauge", inProgressName, data)
	}

	for _, point := range gauge.DataPoints {
		repository, _ := point.Attributes.Value(attribute.Key(repositoryKey))
		if repository.AsString() != repositoryName {
			t.Fatalf("repository = %q, want %q", repository.AsString(), repositoryName)
		}

		name, _ := point.Attributes.Value(attribute.Key(nameKey))
		ages[name.AsString()] = point.Value
	}
}

type ageDelivery struct {
	action, status string
	id             int
	age            time.Duration
}

func TestCheckRunInProgressAge(t *testing.T) {
	t.Parallel()

	const (
		created, queued = "created", "queued"
		completed       = "completed"
		hour            = time.Hour
	)

	for _, test := range []struct {
		name       string
		deliveries []ageDelivery
		want       float64
	}{
		{"an unfinished run shows its age", []ageDelivery{{created, statusInProgress, 7, hour}}, 3600},
		{"a finished run shows no age", []ageDelivery{
			{created, statusInProgress, 7, hour},
			{completed, completed, 7, hour},
			{completed, completed, 8, hour},
		}, 0},
		{"a queued run shows no age", []ageDelivery{{created, queued, 7, hour}}, 0},
		{"a run stuck past the limit is dropped", []ageDelivery{
			{created, statusInProgress, 7, 15 * 24 * hour},
		}, 0},
		{"the oldest run of one name wins", []ageDelivery{
			{created, statusInProgress, 7, hour}, {created, statusInProgress, 8, time.Minute},
		}, 3600},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			consumer, reader := newRecorder(t)

			for _, delivery := range test.deliveries {
				err := consumer.Record(t.Context(), checkRunEvent, checkRunDelivery(
					delivery.action, delivery.status, delivery.id, clockNow().Add(-delivery.age),
				))
				if err != nil {
					t.Fatal(err)
				}
			}

			ages := inProgressAges(t, reader)
			if test.want == 0 && len(ages) != 0 || ages[buildName] != test.want {
				t.Fatalf("ages = %v, want %v for %s", ages, test.want, buildName)
			}
		})
	}
}

func TestCheckRunAgeGrows(t *testing.T) {
	t.Parallel()

	consumer, reader := newRecorder(t)
	now := clockNow()

	consumer.SetClock(func() time.Time { return now })

	err := consumer.Record(t.Context(), checkRunEvent, checkRunDelivery("created", statusInProgress, 7, now))
	if err != nil {
		t.Fatal(err)
	}

	now = now.Add(time.Hour)

	if got := inProgressAges(t, reader)[buildName]; got != time.Hour.Seconds() {
		t.Fatalf("age = %v, want %v", got, time.Hour.Seconds())
	}
}
