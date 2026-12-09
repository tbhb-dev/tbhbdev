// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package errs_test

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"testing"

	"pgregory.net/rapid"

	"go.tbhb.dev/tbhbdev/factory/support/errs"
)

var errSample = errors.New("sample failure")

func TestExitClassValues(t *testing.T) {
	t.Parallel()

	cases := []struct {
		name string
		got  errs.ExitClass
		want int
	}{
		{name: "ok", got: errs.ExitOK, want: 0},
		{name: "failure", got: errs.ExitFailure, want: 1},
		{name: "interrupted", got: errs.ExitInterrupted, want: 2},
		{name: "refused", got: errs.ExitRefused, want: 3},
		{name: "auth", got: errs.ExitAuth, want: 4},
		{name: "usage", got: errs.ExitUsage, want: 64},
		{name: "stale_note", got: errs.ExitStaleNote, want: 75},
	}

	for _, testCase := range cases {
		t.Run(testCase.name, func(t *testing.T) {
			t.Parallel()

			if testCase.got.Int() != testCase.want {
				t.Fatalf("got %d, want %d", testCase.got.Int(), testCase.want)
			}
		})
	}
}

func TestExitCodeTable(t *testing.T) {
	t.Parallel()

	const childStatus = 42

	cases := []struct {
		err  error
		name string
		want errs.ExitClass
	}{
		{name: "nil", err: nil, want: errs.ExitOK},
		{name: "generic", err: fmt.Errorf("boom: %w", errSample), want: errs.ExitFailure},
		{name: "flag", err: &errs.FlagError{Err: fmt.Errorf("bad flag: %w", errSample)}, want: errs.ExitFailure},
		{name: "auth", err: &errs.AuthRequiredError{Err: fmt.Errorf("401: %w", errSample)}, want: errs.ExitAuth},
		{
			name: "stale_note",
			err:  &errs.StaleNoteError{Err: fmt.Errorf("stale: %w", errSample)},
			want: errs.ExitStaleNote,
		},
		{
			name: "child_exit",
			err:  &errs.ChildExitError{Code: childStatus, Err: fmt.Errorf("exit 42: %w", errSample)},
			want: errs.ExitClass(childStatus),
		},
		{name: "canceled", err: fmt.Errorf("op: %w", context.Canceled), want: errs.ExitInterrupted},
		{name: "deadline", err: fmt.Errorf("op: %w", context.DeadlineExceeded), want: errs.ExitFailure},
		{
			name: "explicit_error",
			err: &errs.Error{
				Cause:     nil,
				Code:      "auth_missing",
				Message:   "missing token",
				Hint:      "run tbhbdev auth login",
				ExitClass: errs.ExitAuth,
				Reported:  false,
			},
			want: errs.ExitAuth,
		},
		{
			name: "wrapped_explicit_error",
			err: fmt.Errorf("outer: %w", &errs.Error{
				Cause:     nil,
				Code:      "refused",
				Message:   "policy refused",
				Hint:      "",
				ExitClass: errs.ExitRefused,
				Reported:  false,
			}),
			want: errs.ExitRefused,
		},
		{
			name: "nested_explicit_error",
			err: &errs.Error{
				Cause: &errs.Error{
					Cause:     nil,
					Code:      "",
					Message:   "note is stale",
					Hint:      "",
					ExitClass: errs.ExitStaleNote,
					Reported:  false,
				},
				Code: "", Message: "cannot read note", Hint: "", ExitClass: errs.ExitOK, Reported: false,
			},
			want: errs.ExitStaleNote,
		},
	}

	for _, testCase := range cases {
		t.Run(testCase.name, func(t *testing.T) {
			t.Parallel()

			if got := errs.ExitCode(testCase.err); got != testCase.want {
				t.Fatalf("ExitCode(%v) = %d, want %d", testCase.err, got, testCase.want)
			}
		})
	}
}

func TestWrappingPreservesCausesAndReported(t *testing.T) {
	t.Parallel()

	inner := &errs.Error{
		Cause:     &errs.AuthRequiredError{Err: fmt.Errorf("http 401: %w", errSample)},
		Code:      "auth_required",
		Message:   "authentication required",
		Hint:      "tbhbdev auth login",
		ExitClass: errs.ExitAuth,
		Reported:  true,
	}
	outer := fmt.Errorf("load repo: %w", &errs.Error{
		Cause:     inner,
		Code:      "repo_read",
		Message:   "cannot read repo",
		Hint:      "",
		ExitClass: 0,
		Reported:  false,
	})

	if _, ok := errors.AsType[*errs.AuthRequiredError](outer); !ok {
		t.Fatalf("expected AuthRequiredError in error chain, got %v", outer)
	}

	if !errs.IsReported(outer) {
		t.Fatalf("expected IsReported(outer) to be true")
	}

	if errs.IsReported(errSample) {
		t.Fatalf("expected IsReported(plain) to be false")
	}
}

func TestNamedCauses(t *testing.T) {
	t.Parallel()

	const childStatus = 7

	flagErr := &errs.FlagError{Err: fmt.Errorf("unknown flag: %w", errSample)}
	staleErr := &errs.StaleNoteError{Err: fmt.Errorf("note outdated: %w", errSample)}
	childErr := &errs.ChildExitError{Code: childStatus, Err: fmt.Errorf("child failed: %w", errSample)}

	if _, ok := errors.AsType[*errs.FlagError](fmt.Errorf("wrap: %w", flagErr)); !ok {
		t.Fatal("expected FlagError to unwrap")
	}

	if _, ok := errors.AsType[*errs.StaleNoteError](fmt.Errorf("wrap: %w", staleErr)); !ok {
		t.Fatal("expected StaleNoteError to unwrap")
	}

	gotChild, ok := errors.AsType[*errs.ChildExitError](fmt.Errorf("wrap: %w", childErr))
	if !ok || gotChild.Code != childStatus {
		t.Fatalf("expected ChildExitError code %d, got %+v", childStatus, gotChild)
	}
}

func TestRedactAndSecret(t *testing.T) {
	t.Parallel()

	got := errs.Redact(
		"token=secret-value-long and secret-value and empty",
		"secret-value",
		"secret-value-long",
		"",
	)
	want := "token=[redacted] and [redacted] and empty"

	if got != want {
		t.Fatalf("Redact() = %q, want %q", got, want)
	}

	if masked := errs.Redact("long-token redacted", "long-token", "redacted"); masked != "[redacted] [redacted]" {
		t.Fatalf("Redact() replaced part of a mask: %q", masked)
	}

	secret := errs.Secret("super-secret-token")
	if secret.String() != errs.Redacted || secret.GoString() != errs.Redacted {
		t.Fatalf("Secret formatting leaked: %q / %q", secret.String(), secret.GoString())
	}

	if slog.AnyValue(secret).Resolve().String() != errs.Redacted {
		t.Fatalf("Secret LogValue leaked: %q", slog.AnyValue(secret).Resolve().String())
	}

	encoded, err := json.Marshal(struct {
		Token errs.Secret `json:"token"`
	}{Token: secret})
	if err != nil {
		t.Fatalf("json.Marshal() error = %v", err)
	}

	if string(encoded) != `{"token":"[redacted]"}` {
		t.Fatalf("json.Marshal() = %s, want {\"token\":\"[redacted]\"}", encoded)
	}
}

func TestWrapChainsKeepKindCauseAndOneExitClass(t *testing.T) {
	t.Parallel()

	rapid.Check(t, func(draw *rapid.T) {
		kind := rapid.SampledFrom([]errs.ExitClass{
			errs.ExitFailure, errs.ExitInterrupted, errs.ExitRefused, errs.ExitAuth, errs.ExitUsage, errs.ExitStaleNote,
		}).Draw(draw, "kind")
		reported := rapid.Bool().Draw(draw, "reported")
		depth := rapid.IntRange(0, 12).Draw(draw, "depth")

		kindErr := &errs.Error{
			Cause:     errSample,
			Code:      "inner",
			Message:   "inner failure",
			Hint:      "",
			ExitClass: kind,
			Reported:  reported,
		}

		var chain error = kindErr

		for range depth {
			if rapid.Bool().Draw(draw, "structured") {
				chain = &errs.Error{
					Cause: chain, Code: "", Message: "layer", Hint: "", ExitClass: errs.ExitOK, Reported: false,
				}
			} else {
				chain = fmt.Errorf("layer: %w", chain)
			}
		}

		if got := errs.ExitCode(chain); got != kind {
			draw.Fatalf("ExitCode = %d, want %d at depth %d", got, kind, depth)
		}

		if !errors.Is(chain, kindErr) || !errors.Is(chain, errSample) {
			draw.Fatalf("chain lost the kind or the cause at depth %d", depth)
		}

		if errs.IsReported(chain) != reported {
			draw.Fatalf("IsReported = %v, want %v", !reported, reported)
		}
	})
}
