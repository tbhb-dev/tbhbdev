// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"context"
	"fmt"
	"os"
	"os/exec"
	"strings"

	"golang.org/x/sys/unix"
)

func isMount(path string, stat *unix.Statfs_t) (bool, error) {
	return path == unix.ByteSliceToString(stat.Mntonname[:]), nil
}

func (systemMemory) AvailablePercent() (float64, error) {
	total, err := unix.SysctlUint64("hw.memsize")
	if err != nil {
		return 0, fmt.Errorf("read installed memory: %w", err)
	}

	ctx, cancel := context.WithTimeout(context.Background(), checkBudget)
	defer cancel()

	info, err := exec.CommandContext(ctx, "/usr/bin/vm_stat").Output()
	if err != nil {
		return 0, fmt.Errorf("read virtual memory counters: %w", err)
	}

	// Free, inactive and speculative pages are available for new allocations.
	var pages uint64

	found := 0

	for line := range strings.SplitSeq(string(info), "\n") {
		name, value, _ := strings.Cut(line, ":")
		switch name {
		case "Pages free", "Pages inactive", "Pages speculative":
			var count uint64

			_, err = fmt.Sscan(value, &count)
			if err != nil {
				return 0, fmt.Errorf("parse %s: %w", name, err)
			}

			pages += count
			found++
		}
	}

	const counters = 3
	if found != counters || total == 0 {
		return 0, errMemoryCounters
	}

	return percentage * float64(pages) * float64(os.Getpagesize()) / float64(total), nil
}
