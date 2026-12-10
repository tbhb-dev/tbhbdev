// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package cuevet runs the pinned cue to check a JSON draft against a CUE
// definition.
package cuevet

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"os/exec"
	"time"
)

const timeout = 30 * time.Second

// Refusal means cue ran and the draft did not satisfy the definition.
type Refusal struct {
	Output string
}

func (r *Refusal) Error() string {
	return "cue refused the draft: " + r.Output
}

// Vet checks the JSON draft against the definition in the schema files, given
// as paths. The binary is the pinned cue; the draft goes to its standard input.
func Vet(ctx context.Context, binary, definition string, files []string, draft []byte) error {
	ctx, cancel := context.WithTimeout(ctx, timeout)
	defer cancel()

	args := append([]string{"vet", "--all-errors", "-c", "-d", definition}, files...)
	args = append(args, "json:", "-")

	var stderr bytes.Buffer

	command := exec.CommandContext(ctx, binary, args...) //nolint:gosec // The binary is pinned and the arguments are schema names.
	command.Stdin = bytes.NewReader(draft)
	command.Stderr = &stderr

	err := command.Run()

	var exit *exec.ExitError
	if errors.As(err, &exit) && ctx.Err() == nil {
		return &Refusal{Output: stderr.String()}
	}

	if err != nil {
		return fmt.Errorf("run cue vet: %w", err)
	}

	return nil
}
