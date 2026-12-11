// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"errors"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/contentports"
)

// Exit classes of the content domain. They carry the numbers the Python tools use.
const (
	exitRefused = 3
	exitAuth    = 4
	exitStale   = 75
)

// exitCode maps an error to the status the process ends with.
func exitCode(err error) int {
	if failure, ok := errors.AsType[*contentports.Error](err); ok {
		switch failure.Code {
		case contentports.CodeInvalid, contentports.CodeProse, contentports.CodeSecret:
			return exitRefused
		case contentports.CodeAuth:
			return exitAuth
		case contentports.CodeStale:
			return exitStale
		}
	}

	return exitFailure
}
