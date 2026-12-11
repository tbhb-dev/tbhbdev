// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package agent

import (
	"context"
	"errors"
)

// OS is the operating system of a host.
type OS string

// Hosts run Linux or macOS.
const (
	Linux OS = "linux"
	MacOS OS = "macos"
)

// Profile is the purpose of a run.
type Profile string

// Profiles a launch can request.
const (
	Build  Profile = "build"
	Review Profile = "review"
)

var errUnparsable = errors.New("unparsable output")

// RefusalError reports that a host refuses a launch. Its message names the host and the reason.
type RefusalError struct{ message string }

func (e *RefusalError) Error() string { return e.message }

// Host is one configured host and the limits it applies to a launch.
// A LoadLimit of 0 means the host's CPU count.
type Host struct {
	Name                      string
	OS                        OS
	Arch                      string
	Account                   string
	LoadLimit                 int
	MinMemoryAvailablePercent int
	MaxSwapUsedPercent        int
	MaxMemoryPressureAvg10    int
	MaxMemoryPressureLevel    int
	MaxConcurrentRuns         int
	LimitsWarnOnly            bool
}

// Request is what a launch asks of a host.
type Request struct {
	OS              OS
	Profile         Profile
	RunMemoryMiB    int
	ReviewMemoryMiB int
	IgnoreLimits    bool
}

// Prober reads a host. Limits returns the one-line limits probe, with an optional count line.
// SlotFull reports whether the host has no free slot for the run.
type Prober interface {
	Limits(ctx context.Context, host Host) (string, error)
	SlotFull(ctx context.Context, host Host) (bool, error)
}

func (r Request) memoryMiB() int64 {
	if r.Profile == Review {
		return int64(r.ReviewMemoryMiB)
	}

	return int64(r.RunMemoryMiB)
}

// admit probes one host and judges its limits and slot. It returns the warning to print.
func admit(ctx context.Context, host Host, req Request, probes Prober, ignore bool) (string, error) {
	text, readErr := probes.Limits(ctx, host)

	message, refuse := judge(host, text, readErr, req.memoryMiB(), ignore)
	if refuse {
		return "", &RefusalError{message}
	}

	if ignore {
		return message, nil
	}

	full, err := probes.SlotFull(ctx, host)
	if err == nil && full {
		return "", &RefusalError{host.Name + ": no free slot"}
	}

	return message, nil
}

// Admit checks a named host. A host with max_concurrent_runs 0 is refused without a probe,
// whatever the overrides. A refusal names no alternative.
func Admit(ctx context.Context, host Host, req Request, probes Prober) (string, error) {
	if host.MaxConcurrentRuns == 0 {
		return "", &RefusalError{host.Name + ": max_concurrent_runs is 0"}
	}

	return admit(ctx, host, req, probes, req.IgnoreLimits)
}
