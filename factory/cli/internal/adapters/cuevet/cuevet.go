// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package cuevet runs the pinned CUE executable for content validation.
package cuevet

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"path/filepath"
	"strings"
	"time"

	"go.tbhb.dev/tbhbdev/factory/support/process"
)

const (
	cueTimeout = 30 * time.Second
	patterns   = `{
		epic: #EpicShapeBan, feature: #FeatureShape, task: #TaskShape,
		defect: #DefectShape, ci: #CIRestatement
	}`
)

// Validator uses an absolute path to pinned CUE and a directory containing the
// trusted schema files.
type Validator struct {
	Binary    string
	SchemaDir string
}

// Vet checks the normalized JSON draft against the trusted files and definition.
func (v Validator) Vet(ctx context.Context, files []string, definition string, draft []byte) error {
	args := v.addFiles([]string{"vet", "--all-errors", "-c", "-d", definition}, files)
	_, err := v.run(ctx, append(args, "json:", "-"), bytes.NewReader(draft))

	return err
}

// Patterns exports the issue patterns from the shared schema files.
func (v Validator) Patterns(ctx context.Context, shared []string) (map[string]string, error) {
	args := v.addFiles([]string{"export"}, shared)

	out, err := v.run(ctx, append(args, "-e", patterns, "--out", "json"), nil)
	if err != nil {
		return nil, err
	}

	var rules map[string]string

	err = json.Unmarshal(out, &rules)
	if err != nil {
		return nil, fmt.Errorf("decode CUE patterns: %w", err)
	}

	return rules, nil
}

func (v Validator) addFiles(args, files []string) []string {
	for _, file := range files {
		args = append(args, filepath.Join(v.SchemaDir, file))
	}

	return args
}

func (v Validator) run(ctx context.Context, args []string, input io.Reader) ([]byte, error) {
	ctx, cancel := context.WithTimeout(ctx, cueTimeout)
	defer cancel()

	var stdout, stderr bytes.Buffer

	err := (process.Runner{}).Run(ctx, process.Command{
		Path:   v.Binary,
		Args:   args,
		Stdin:  input,
		Stdout: &stdout,
		Stderr: &stderr,
		Env:    nil,
	})
	if err != nil {
		if detail := strings.TrimSpace(stderr.String()); detail != "" {
			return nil, fmt.Errorf("cue %s: %w: %s", args[0], err, detail)
		}

		return nil, fmt.Errorf("cue %s: %w", args[0], err)
	}

	return stdout.Bytes(), nil
}
