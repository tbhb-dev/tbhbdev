// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package recorder

import (
	"time"

	"go.opentelemetry.io/otel/trace"
)

// SetClock replaces the clock the eligibility rule reads.
func (r *Recorder) SetClock(now func() time.Time) { r.now = now }

// SetTracer replaces the tracer that records merge spans.
func (r *Recorder) SetTracer(tracer trace.Tracer) { r.tracer = tracer }
