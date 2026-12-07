// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package config

import "fmt"

// Layer ranks one configuration source. A higher layer overrides a lower one.
type Layer int

// The eight configuration layers, lowest precedence first.
const (
	LayerDefaults Layer = iota + 1
	LayerSystem
	LayerUser
	LayerRepository
	LayerLocal
	LayerWorktree
	LayerEnvironment
	LayerFlags
)

// String returns the layer name used in diagnostics.
func (l Layer) String() string {
	names := [...]string{"defaults", "system", "user", "repository", "local", "worktree", "environment", "flags"}
	if l < LayerDefaults || int(l) > len(names) {
		return "unknown"
	}

	return names[l-1]
}

// Origin names the layer and source that supplied a value.
type Origin struct {
	Source string
	Layer  Layer
}

// Value is one effective setting with its origin.
type Value struct {
	Value  any
	Origin Origin
	Secret bool
}

// Display returns the value as shown to an operator, masking secrets.
func (v Value) Display() string {
	if v.Secret {
		return "********"
	}

	return fmt.Sprint(v.Value)
}
