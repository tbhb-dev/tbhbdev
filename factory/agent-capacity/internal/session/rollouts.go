// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package session

import (
	"errors"
	"io/fs"
	"os"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/capacity"
)

// cleanRollouts removes Codex rollout files older than the weekly usage window. The alias root confines every
// lookup, so a component swapped for a link can't point outside the account directory. A swap between the checks and
// the open of codex/sessions is caught by the same-file comparison below. A swap of codex alone, before the check of
// codex/sessions, leaves the cleanup inside the alias on a directory that passed every check, which is the bound.
func (sys system) cleanRollouts(alias *os.Root, now time.Time) error {
	var sessions fs.FileInfo

	for _, name := range []string{vendorCodex, "codex/sessions"} {
		info, err := alias.Lstat(name)
		if errors.Is(err, fs.ErrNotExist) {
			return nil
		}

		if err != nil || !info.IsDir() {
			return ErrArguments
		}

		sessions = info
	}

	root, err := alias.OpenRoot("codex/sessions")
	if err != nil {
		return ErrArguments
	}
	defer root.Close()

	opened, _ := sys.statRoot(root, ".") //nolint:errcheck // The nil result carries the error.
	if !os.SameFile(sessions, opened) {
		return ErrArguments
	}

	err = fs.WalkDir(root.FS(), ".", func(name string, entry fs.DirEntry, walkErr error) error {
		if walkErr != nil {
			return ErrArguments
		}

		// gomutants:disable-next-line BRANCH_IF reason="The later check skips these entries too."
		if !entry.Type().IsRegular() {
			return nil
		}

		return removeOldRollout(root, name, now)
	})
	if err != nil {
		return ErrArguments
	}

	return nil
}

func removeOldRollout(root *os.Root, name string, now time.Time) error {
	info, err := root.Lstat(name)
	if err != nil {
		return ErrArguments
	}

	if !info.Mode().IsRegular() || now.Sub(info.ModTime()) <= capacity.CodexWeeklyWindow {
		return nil
	}

	if root.Remove(name) != nil {
		return ErrArguments
	}

	return nil
}
