// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"context"
	"errors"
	"fmt"
	"net"
	"path/filepath"
	"syscall"

	"golang.org/x/sys/unix"
)

const percentage = 100

var _ error = syscall.Errno(0)

var (
	errMemoryCounters = errors.New("available memory counters are missing")
	errDiskCapacity   = errors.New("the mount has no usable disk capacity")
)

type systemNetwork struct{ dialer net.Dialer }

// Reach asks the host's SSH port for a TCP response. A refusal also shows that the host answered.
func (n *systemNetwork) Reach(ctx context.Context, host string) error {
	conn, err := n.dialer.DialContext(ctx, "tcp", net.JoinHostPort(host, "22"))
	if errors.Is(err, syscall.ECONNREFUSED) {
		return nil
	}

	if err != nil {
		return fmt.Errorf("reach host: %w", err)
	}

	_ = conn.Close()

	return nil
}

type systemDisk []string

// Usage reports the fullest disk across the requested path and all configured mounts.
func (d systemDisk) Usage(path string) (DiskUsage, error) {
	var worst float64

	for _, mount := range append([]string{path}, d...) {
		resolved, err := filepath.EvalSymlinks(mount)
		if err != nil {
			return DiskUsage{}, fmt.Errorf("resolve disk path: %w", err)
		}

		var stat unix.Statfs_t

		err = unix.Statfs(resolved, &stat)
		if err != nil {
			return DiskUsage{}, fmt.Errorf("read disk capacity: %w", err)
		}

		mounted, err := isMount(resolved, &stat)
		if err != nil || !mounted {
			return DiskUsage{}, err
		}

		used := float64(stat.Blocks) - float64(stat.Bfree)

		capacity := used + float64(stat.Bavail)
		if capacity <= 0 {
			return DiskUsage{}, errDiskCapacity
		}

		worst = max(worst, percentage*used/capacity)
	}

	return DiskUsage{UsedPercent: worst, MountPoint: true}, nil
}

type systemMemory struct{}
