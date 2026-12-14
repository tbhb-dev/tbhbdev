// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package report

import "time"

const escapePeriod = 14 * 24 * time.Hour

// FollowUp records paired observations with a shared exposure start.
type FollowUp struct {
	StartedAt time.Time   `json:"startedAt,omitzero"`
	Loop      Observation `json:"loop,omitzero"`
	Workflow  Observation `json:"workflow,omitzero"`
}

// Observation is immutable evidence about a guard decision and the first observed escape.
type Observation struct {
	ObservedThrough time.Time `json:"observedThrough,omitzero"`
	EscapeAt        time.Time `json:"escapeAt,omitzero"`
	GuardBlocked    *bool     `json:"guardBlocked,omitempty"`
}

// EngineEvidence summarizes linked admissions with a recorded exposure.
type EngineEvidence struct {
	GuardTrend   map[string]Guards `json:"guardTrend"`
	Calibration  Calibration       `json:"calibration"`
	Day14Escapes int               `json:"day14Escapes"`
}

// Calibration counts admission decisions with a known day-14 outcome and those that agreed with it.
type Calibration struct {
	Observed int `json:"observed"`
	Agreed   int `json:"agreed"`
}

// Guards counts recorded guard decisions by UTC day of exposure.
type Guards struct {
	Checked int `json:"checked"`
	Blocked int `json:"blocked"`
}

type day14Outcome string

const (
	outcomeUnknown day14Outcome = ""
	outcomeEscaped day14Outcome = "escaped"
	outcomeClear   day14Outcome = "clear"
)

func (c *collector) observeAdmission(adm Admission) {
	follow := adm.FollowUp
	if follow.StartedAt.IsZero() || follow.StartedAt.After(c.asOf) {
		c.unknown("missing_exposure", "missing_exposure:"+adm.ID)

		return
	}

	c.exposure++

	loop := c.observeEngine(EngineLoop, adm.ID, follow.StartedAt, follow.Loop, adm.LoopPassed)
	workflow := c.observeEngine(EngineWorkflow, adm.ID, follow.StartedAt, follow.Workflow, adm.WorkflowPassed)

	if loop != outcomeUnknown && workflow != outcomeUnknown && loop != workflow {
		c.discrepancy("day14_outcome_mismatch", adm.ID, "loop="+string(loop)+" workflow="+string(workflow))
	}
}

func (c *collector) observeEngine(
	engine, admissionID string, start time.Time, observation Observation, passed bool,
) day14Outcome {
	summary := c.evidence[engine]
	if observation.GuardBlocked == nil {
		c.unknown("guard_observation", "guard_observation:"+admissionID+":"+engine)
	} else {
		day := start.UTC().Format(time.DateOnly)
		guard := summary.GuardTrend[day]
		guard.Checked++

		if *observation.GuardBlocked {
			guard.Blocked++
		}

		summary.GuardTrend[day] = guard
	}

	outcome := observation.outcome(start, c.asOf)
	switch outcome {
	case outcomeUnknown:
		c.unknown("day14_outcome", "day14_outcome:"+admissionID+":"+engine)
	case outcomeEscaped, outcomeClear:
		summary.Calibration.Observed++

		if outcome == outcomeEscaped {
			summary.Day14Escapes++
		}

		if passed == (outcome == outcomeClear) {
			summary.Calibration.Agreed++
		}
	}

	c.evidence[engine] = summary

	return outcome
}

func (o Observation) outcome(start, asOf time.Time) day14Outcome {
	deadline := start.Add(escapePeriod)
	if !o.EscapeAt.IsZero() {
		if o.EscapeAt.Before(start) || o.EscapeAt.After(asOf) {
			return outcomeUnknown
		}

		if !o.EscapeAt.After(deadline) {
			return outcomeEscaped
		}
	}

	if !o.ObservedThrough.Before(deadline) && !o.ObservedThrough.After(asOf) {
		return outcomeClear
	}

	return outcomeUnknown
}
