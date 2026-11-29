// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

//go:build unix && !aix && (!solaris || illumos)

package main

import (
	"os"
	"syscall"
)

func lockGatewayLog(file *os.File) error {
	return os.NewSyscallError("lock gateway log", syscall.Flock(int(file.Fd()), syscall.LOCK_EX))
}

func unlockGatewayLog(file *os.File) error {
	return os.NewSyscallError("unlock gateway log", syscall.Flock(int(file.Fd()), syscall.LOCK_UN))
}
