// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package session

import "syscall"

// testSystem returns the real system with calls that record the process IDs the runner signals and ends.
func testSystem() system {
	sys := realSystem()
	sys.exited = func(pid int) { exitedPIDs.Store(pid, true) }
	sys.signal = func(pid int, signal syscall.Signal) error {
		signalTargets.Add(int64(pid))

		return syscall.Kill(pid, signal)
	}

	return sys
}
