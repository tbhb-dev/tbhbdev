// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"fmt"
	"os"
	"strings"

	"golang.org/x/sys/unix"
)

func isMount(path string, _ *unix.Statfs_t) (bool, error) {
	info, err := os.ReadFile("/proc/self/mountinfo")
	if err != nil {
		return false, fmt.Errorf("read mount table: %w", err)
	}

	const mountField = 4

	escaped := strings.NewReplacer(`\`, `\134`, " ", `\040`, "\t", `\011`, "\n", `\012`).Replace(path)

	for line := range strings.SplitSeq(string(info), "\n") {
		fields := strings.Split(line, " ")
		if len(fields) > mountField && fields[mountField] == escaped {
			return true, nil
		}
	}

	return false, nil
}

func (systemMemory) AvailablePercent() (float64, error) {
	info, err := os.ReadFile("/proc/meminfo")
	if err != nil {
		return 0, fmt.Errorf("read memory counters: %w", err)
	}

	var total, available uint64

	found := false

	for line := range strings.SplitSeq(string(info), "\n") {
		name, value, _ := strings.Cut(line, ":")
		switch name {
		case "MemTotal":
			_, err = fmt.Sscan(value, &total)
		case "MemAvailable":
			_, err = fmt.Sscan(value, &available)
			found = true
		}

		if err != nil {
			return 0, fmt.Errorf("parse %s: %w", name, err)
		}
	}

	if !found || total == 0 {
		return 0, errMemoryCounters
	}

	return percentage * float64(available) / float64(total), nil
}
