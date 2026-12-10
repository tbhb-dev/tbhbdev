// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package draft reads draft files and prints the findings of a refused write
// in one format: PATH:LINE:COL: STAGE RULE: MESSAGE.
package draft

import (
	"fmt"
	"io/fs"
	"strings"

	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/write"
)

// MaxPerStage is the most findings that Format prints for a stage.
const MaxPerStage = 20

// Read parses the draft file at path in fsys.
func Read(fsys fs.FS, path string) (*doc.Document, error) {
	data, err := fs.ReadFile(fsys, path)
	if err != nil {
		return nil, fmt.Errorf("draft: read: %w", err)
	}

	return doc.Parse(data, doc.Markdown), nil
}

// Format prints the findings of refused for the draft at path, or an ok line
// when refused is nil. A write reports no column, so every line has column 1,
// and the message is the refusal code. A refusal without findings prints one
// line with its cause.
func Format(path string, refused *write.Error) string {
	if refused == nil {
		return path + ": ok\n"
	}

	var out strings.Builder

	if len(refused.Findings) == 0 {
		fmt.Fprintf(&out, "%s:1:1: %s %s: %v\n", path, refused.Stage, refused.Code, refused.Cause)

		return out.String()
	}

	shown := refused.Findings[:min(len(refused.Findings), MaxPerStage)]
	for _, f := range shown {
		fmt.Fprintf(&out, "%s:%d:1: %s %s: %s\n", path, max(f.Line, 1), refused.Stage, f.Rule, refused.Code)
	}

	total := len(refused.Findings)
	noun := "findings"

	if total == 1 {
		noun = "finding"
	}

	fmt.Fprintf(&out, "%d %s", total, noun)

	if hidden := total - len(shown); hidden > 0 {
		fmt.Fprintf(&out, ", %d not shown", hidden)
	}

	out.WriteString("\n")

	return out.String()
}
