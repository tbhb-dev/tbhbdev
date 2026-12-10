// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cuevet_test

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/cuevet"
)

func pinnedCue(t *testing.T) string {
	t.Helper()

	return filepath.Join(os.Getenv("TEST_SRCDIR"), os.Getenv("CUE_BINARY"))
}

func TestVetRunsThePinnedCue(t *testing.T) {
	t.Parallel()

	file := filepath.Join(t.TempDir(), "note.cue")

	err := os.WriteFile(file, []byte("#Note: {text: string, count: int}\n"), 0o600)
	if err != nil {
		t.Fatal(err)
	}

	ctx := context.Background()

	err = cuevet.Vet(ctx, pinnedCue(t), "#Note", []string{file}, []byte(`{"text": "a", "count": 1}`))
	if err != nil {
		t.Errorf("Vet(valid draft) = %v", err)
	}

	err = cuevet.Vet(ctx, pinnedCue(t), "#Note", []string{file}, []byte(`{"text": "a", "count": "x"}`))

	var refusal *cuevet.RefusalError
	if !errors.As(err, &refusal) || !strings.Contains(refusal.Output, "count") {
		t.Errorf("Vet(invalid draft) = %v, want a refusal naming count", err)
	}

	err = cuevet.Vet(ctx, filepath.Join(t.TempDir(), "missing"), "#Note", []string{file}, nil)
	if err == nil || errors.As(err, &refusal) {
		t.Errorf("Vet(missing binary) = %v, want a run error", err)
	}
}
