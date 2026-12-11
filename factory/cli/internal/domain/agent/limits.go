// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package agent

import (
	"fmt"
	"math"
	"strconv"
	"strings"
)

const (
	probeFields     = 8
	unknown         = "-"
	unfitLine       = "unfit"
	maxSwapInPerSec = 1000
	kibPerMiB       = 1024
	percent         = 100
	maxProbeLines   = 2
	maxCounts       = 2
)

// reading is the host's 1-minute load and CPU count, with memory and swap in KiB.
// A nil pressure or swapIn is unknown.
type reading struct {
	pressure, swapIn                              *float64
	load                                          float64
	cpus, memTotal, memAvailable, swapTotal, swap int64
}

// finite parses a probe field that must be a non-negative, finite number.
func finite(field string) (float64, bool) {
	value, err := strconv.ParseFloat(field, 64)

	return value, err == nil && !math.IsNaN(value) && !math.IsInf(value, 0) && value >= 0
}

// optional parses a pressure or swap-in field, where "-" is unknown and nil.
func optional(field string) (*float64, bool) {
	if field == unknown {
		return nil, true
	}

	value, ok := finite(field)

	return &value, ok
}

// parseReading reads the eight probe fields: load, CPUs, memory total and available,
// swap total and used, memory pressure and swap-in.
func parseReading(text string) (reading, error) {
	var got reading

	parts := strings.Fields(text)
	if len(parts) != probeFields {
		return got, errUnparsable
	}

	load, loadOK := finite(parts[0])
	pressure, pressureOK := optional(parts[6])
	swapIn, swapInOK := optional(parts[7])
	got.pressure, got.swapIn, got.load = pressure, swapIn, load
	sizes := []*int64{&got.cpus, &got.memTotal, &got.memAvailable, &got.swapTotal, &got.swap}

	for i, size := range sizes {
		value, err := strconv.ParseInt(parts[i+1], 10, 64)
		if err != nil || value < 0 {
			return got, errUnparsable
		}

		*size = value
	}

	if !loadOK || !pressureOK || !swapInOK || got.cpus == 0 || got.memTotal == 0 {
		return got, errUnparsable
	}

	return got, nil
}

// splitProbe separates a final "unfit" line, which the host prints when its fitness file says so,
// then reads the reading line and the optional "TOTAL [RECENT]" line.
func splitProbe(text string) (reading, int, bool, error) {
	lines := strings.Split(strings.TrimSuffix(text, "\n"), "\n")
	unfit := lines[len(lines)-1] == unfitLine

	if unfit {
		lines = lines[:len(lines)-1]
	}

	if len(lines) == 0 || len(lines) > maxProbeLines {
		return reading{}, 0, unfit, errUnparsable
	}

	got, err := parseReading(lines[0])
	if err != nil || len(lines) == 1 {
		return got, 0, unfit, err
	}

	recent, err := recentRuns(strings.Fields(lines[1]))

	return got, recent, unfit, err
}

// recentRuns reads the counts of `TOTAL [RECENT]`. A lone total counts as all recent.
func recentRuns(counts []string) (int, error) {
	numbers := make([]int, len(counts))

	for idx, count := range counts {
		number, err := strconv.Atoi(count)
		if err != nil || number < 0 || count != strconv.Itoa(number) {
			return 0, errUnparsable
		}

		numbers[idx] = number
	}

	switch {
	case len(numbers) == 0:
		return 0, nil
	case len(numbers) == 1:
		return numbers[0], nil
	case len(numbers) == maxCounts && numbers[1] <= numbers[0]:
		return numbers[1], nil
	}

	return 0, errUnparsable
}

// pressure returns the refusals and the warnings that the reading's pressure and swap raise.
// Swap fill only warns when pressure or swap-in is known.
func pressure(host Host, got reading) ([]string, []string) {
	var swap string

	if percent*got.swap > int64(host.MaxSwapUsedPercent)*got.swapTotal {
		used := float64(percent*got.swap) / float64(got.swapTotal)
		swap = fmt.Sprintf("swap used %.0f%% > %d%%", used, host.MaxSwapUsedPercent)
	}

	value, limit, name, unit := got.pressure, host.MaxMemoryPressureAvg10, "memory pressure avg10", ""

	switch {
	case value == nil && got.swapIn == nil:
		if swap != "" {
			return []string{swap}, nil
		}

		return nil, nil
	case value == nil:
		value, limit, name, unit = got.swapIn, maxSwapInPerSec, "swap-in", " pages/s"
	case host.OS == MacOS:
		limit, name = host.MaxMemoryPressureLevel, "memory pressure level"
	}

	var refusals, warnings []string

	if swap != "" {
		warnings = []string{swap}
	}

	if *value >= float64(limit) {
		refusals = []string{fmt.Sprintf("%s %g%s >= limit %d", name, *value, unit, limit)}
	}

	return refusals, warnings
}

func reservation(available, memoryMiB int64, recent int) string {
	if available >= int64(recent+1)*memoryMiB*kibPerMiB {
		return ""
	}

	target := fmt.Sprintf("reservation %d MiB", memoryMiB)
	if recent > 0 {
		target = fmt.Sprintf("%d * reservation %d MiB (%d recently admitted)", recent+1, memoryMiB, recent)
	}

	return fmt.Sprintf("memory available %d KiB < %s", available, target)
}

// problems lists what keeps the host from admitting a run, then the notes that never refuse.
func problems(host Host, got reading, memoryMiB int64, recent int) ([]string, []string) {
	var found []string

	limit := int64(host.LoadLimit)
	if limit == 0 {
		limit = got.cpus
	}

	if got.load >= float64(limit) {
		found = append(found, fmt.Sprintf("load %g >= limit %d", got.load, limit))
	}

	free := float64(percent*got.memAvailable) / float64(got.memTotal)
	if free < float64(host.MinMemoryAvailablePercent) {
		found = append(found, fmt.Sprintf("memory available %.0f%% < %d%%", free, host.MinMemoryAvailablePercent))
	}

	if text := reservation(got.memAvailable, memoryMiB, recent); text != "" {
		found = append(found, text)
	}

	refusals, notes := pressure(host, got)

	return append(found, refusals...), notes
}

// judge decides from the probe text, or from the cause of a failed read, whether the host
// admits a run. It returns the message to print and whether to refuse. A warn-only host and
// ignore turn a refusal into a warning.
func judge(host Host, text string, readErr error, memoryMiB int64, ignore bool) (string, bool) {
	var (
		found, notes []string
		unfit        bool
		message      string
		refuse       bool
	)

	if readErr != nil {
		found = []string{"cannot read host limits: " + readErr.Error()}
	} else {
		var (
			got    reading
			recent int
			err    error
		)

		got, recent, unfit, err = splitProbe(text)
		if err != nil {
			found = []string{"cannot read host limits: " + err.Error()}
		} else {
			found, notes = problems(host, got, memoryMiB, recent)
		}
	}

	switch {
	case len(found) == 0 && len(notes) > 0:
		message = "warning: " + host.Name + ": " + strings.Join(notes, "; ")
	case len(found) > 0:
		message = host.Name + ": " + strings.Join(append(found, notes...), "; ")
		if host.LimitsWarnOnly || ignore {
			message = "warning: " + message
		} else {
			message += "; pass --ignore-limits to launch anyway"
			refuse = true
		}
	}

	if unfit {
		message = strings.TrimPrefix(message+"\nwarning: "+host.Name+": host fitness check failed", "\n")
	}

	return message, refuse
}
