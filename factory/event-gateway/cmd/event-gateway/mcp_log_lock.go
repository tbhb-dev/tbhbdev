// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

//go:build unix && !aix && (!solaris || illumos)

package main

import (
	"fmt"
	"os"
	"syscall"
)

func lockGatewayLog(file *os.File) error {
	return flockGatewayLog(file, syscall.LOCK_EX)
}

func unlockGatewayLog(file *os.File) error {
	return flockGatewayLog(file, syscall.LOCK_UN)
}

func flockGatewayLog(file *os.File, operation int) error {
	err := syscall.Flock(int(file.Fd()), operation)
	if err != nil {
		return fmt.Errorf("flock gateway log: %w", err)
	}

	return nil
}
