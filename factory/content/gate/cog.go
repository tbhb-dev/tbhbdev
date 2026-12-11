// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package gate

import (
	"context"

	"go.tbhb.dev/tbhbdev/factory/content/kind"
	"go.tbhb.dev/tbhbdev/factory/content/write"
)

// Cog is a write.Linter that runs `cog verify` on a commit message. It
// ignores the profile, since the check has no settings.
type Cog struct {
	Runner Runner
	Exe    string
}

// Lint reports one finding on line 1 when text is not a Conventional Commit.
func (c Cog) Lint(ctx context.Context, _ kind.LintProfile, text []byte) ([]write.Finding, error) {
	_, code, err := run(ctx, c.Runner, Cmd{c.Exe, []string{"verify", string(text)}, "", nil}, 0, 1)
	if err != nil || code == 0 {
		return nil, err
	}

	return []write.Finding{{Rule: "cog", Line: 1}}, nil
}
