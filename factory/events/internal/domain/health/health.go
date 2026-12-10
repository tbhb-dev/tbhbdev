// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package health holds the readiness state of the events service.
package health

import "sync/atomic"

// State reports whether the service accepts traffic. The zero value is not ready.
type State struct {
	ready atomic.Bool
}

// SetReady marks the service ready or not ready.
func (s *State) SetReady(ready bool) {
	s.ready.Store(ready)
}

// Ready reports whether the service accepts traffic.
func (s *State) Ready() bool {
	return s.ready.Load()
}
