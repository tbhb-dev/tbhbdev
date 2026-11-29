// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

//go:build !unix || aix || (solaris && !illumos)

package main

import "os"

func lockGatewayLog(*os.File) error {
	return nil
}

func unlockGatewayLog(*os.File) error {
	return nil
}
