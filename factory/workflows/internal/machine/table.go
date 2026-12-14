// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package machine describes workflow transitions.
package machine

import (
	"errors"
	"fmt"
	"strings"
)

// ErrNoRow marks a state and event pair that the table does not handle.
var ErrNoRow = errors.New("no transition row")

// Row describes a transition for an event in a state.
type Row[S, E ~string] struct {
	From   S
	Event  E
	To     S
	Ignore bool
}

// Ignored records that an event leaves the state unchanged without taking a transition.
func Ignored[S, E ~string](state S, event E) Row[S, E] {
	return Row[S, E]{From: state, Event: event, To: state, Ignore: true}
}

// Table holds rows in candidate order.
type Table[S, E ~string] []Row[S, E]

// Candidates returns the rows for the pair in table order, including ignored rows.
func (table Table[S, E]) Candidates(state S, event E) ([]Row[S, E], error) {
	var rows []Row[S, E]

	for _, row := range table {
		if row.From == state && row.Event == event {
			rows = append(rows, row)
		}
	}

	if len(rows) == 0 {
		return nil, fmt.Errorf("%w for state %q, event %q", ErrNoRow, state, event)
	}

	return rows, nil
}

// CheckTotal reports the first missing pair from the supplied states and events.
func (table Table[S, E]) CheckTotal(states []S, events []E) error {
	for _, state := range states {
		for _, event := range events {
			_, err := table.Candidates(state, event)
			if err != nil {
				return err
			}
		}
	}

	return nil
}

// Mermaid renders rows in table order as a state diagram. State names are Mermaid identifiers.
func (table Table[S, E]) Mermaid() string {
	var diagram strings.Builder
	diagram.WriteString("stateDiagram-v2\n")

	for _, row := range table {
		label := string(row.Event)
		if row.Ignore {
			label += " (ignored)"
		}

		fmt.Fprintf(&diagram, "    %s --> %s: %s\n", row.From, row.To, label)
	}

	return diagram.String()
}
