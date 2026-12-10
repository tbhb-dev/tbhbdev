// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package session

import (
	"io/fs"
	"os"
	"os/exec"
	"syscall"
)

// system holds the calls into the operating system that the runner makes. A value carries them, so a test replaces
// one on its own value and no package variable is shared between tests.
type system struct {
	// signal sends a signal to a process or, with a negative ID, to a process group.
	signal func(pid int, signal syscall.Signal) error
	// exited runs after a process result is queued on done.
	exited func(pid int)
	// statRoot reads the file information of a name inside a root.
	statRoot func(root *os.Root, name string) (fs.FileInfo, error)
	// listing returns the command that lists every process with its parent.
	listing func() *exec.Cmd
}

func realSystem() system {
	return system{
		signal:   syscall.Kill,
		exited:   func(int) {},
		statRoot: (*os.Root).Stat,
		listing: func() *exec.Cmd {
			//nolint:noctx // A timer stops a stuck listing, which keeps the callers free of a context parameter.
			return exec.Command("/bin/ps", "-A", "-o", "pid=,ppid=")
		},
	}
}
