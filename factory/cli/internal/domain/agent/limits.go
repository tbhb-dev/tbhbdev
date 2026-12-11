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
	probeFields      = 8
	unknown          = "-"
	unfitLine        = "unfit"
	maxSwapInPerSec  = 1000
	kibPerMiB        = 1024
	percent          = 100
	unreadableDetail = "unparsable output"
)

// reading is the host's 1-minute load and CPU count, with memory and swap in KiB.
// A nil pressure or swapIn is unknown.
type reading struct {
	pressure, swapIn                              *float64
	load                                          float64
	cpus, memTotal, memAvailable, swapTotal, swap int64
}

// parseReading reads the eight probe fields: load, CPUs, memory total and available,
// swap total and used, memory pressure and swap-in.
func parseReading(text string) (reading, error) {
	var got reading

	parts := strings.Fields(text)
	if len(parts) != probeFields {
		return got, errUnparsable
	}

	var err error

	got.load, err = strconv.ParseFloat(parts[0], 64)
	if err != nil || math.IsNaN(got.load) || math.IsInf(got.load, 0) || got.load < 0 {
		return got, errUnparsable
	}

	sizes := []*int64{&got.cpus, &got.memTotal, &got.memAvailable, &got.swapTotal, &got.swap}
	for i, size := range sizes {
		*size, err = strconv.ParseInt(parts[i+1], 10, 64)
		if err != nil || *size < 0 {
			return got, errUnparsable
		}
	}

	if got.cpus == 0 || got.memTotal == 0 {
		return got, errUnparsable
	}

	for i, dst := range []**float64{&got.pressure, &got.swapIn} {
		if parts[i+6] == unknown {
			continue
		}

		value, err := strconv.ParseFloat(parts[i+6], 64)
		if err != nil || math.IsNaN(value) || math.IsInf(value, 0) || value < 0 {
			return got, errUnparsable
		}

		*dst = &value
	}

	return got, nil
}

// splitProbe separates a final "unfit" line, which the host prints when its fitness file says so,
// then reads the reading line and the optional "TOTAL [RECENT]" line.
func splitProbe(text string) (got reading, recent int, unfit bool, err error) {
	lines := strings.Split(strings.TrimSuffix(text, "\n"), "\n")
	if lines[len(lines)-1] == unfitLine {
		lines, unfit = lines[:len(lines)-1], true
	}

	if len(lines) > 2 { //nolint:mnd // a reading line and an optional count line
		return got, 0, unfit, errUnparsable
	}

	got, err = parseReading(lines[0])
	if err != nil || len(lines) == 1 {
		return got, 0, unfit, err
	}

	counts := strings.Fields(lines[1])

	numbers := make([]int, len(counts))
	for i, count := range counts {
		numbers[i], err = strconv.Atoi(count)
		if err != nil || numbers[i] < 0 || count != strconv.Itoa(numbers[i]) {
			return got, 0, unfit, errUnparsable
		}
	}

	switch len(numbers) {
	case 0:
		return got, 0, unfit, nil
	case 1:
		return got, numbers[0], unfit, nil
	case 2: //nolint:mnd // TOTAL RECENT
		if numbers[1] > numbers[0] {
			return got, 0, unfit, errUnparsable
		}

		return got, numbers[1], unfit, nil
	}

	return got, 0, unfit, errUnparsable
}

// pressure returns the refusals and the warnings that the reading's pressure and swap raise.
// Swap fill only warns when pressure or swap-in is known.
func pressure(host Host, got reading) (refusals, warnings []string) {
	var swap string

	if percent*got.swap > int64(host.MaxSwapUsedPercent)*got.swapTotal {
		swap = fmt.Sprintf("swap used %.0f%% > %d%%", float64(percent*got.swap)/float64(got.swapTotal), host.MaxSwapUsedPercent)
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
func problems(host Host, got reading, memoryMiB int64, recent int) (found, notes []string) {
	limit := int64(host.LoadLimit)
	if limit == 0 {
		limit = got.cpus
	}

	if got.load >= float64(limit) {
		found = append(found, fmt.Sprintf("load %g >= limit %d", got.load, limit))
	}

	if free := float64(percent*got.memAvailable) / float64(got.memTotal); free < float64(host.MinMemoryAvailablePercent) {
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
func judge(host Host, text string, readErr error, memoryMiB int64, ignore bool) (message string, refuse bool) {
	var (
		found, notes []string
		unfit        bool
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
