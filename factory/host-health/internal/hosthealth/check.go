// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"context"
	"fmt"
	"slices"
	"sync"
	"time"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/metric"
	"go.temporal.io/sdk/activity"
)

// Limits of the checks and the time budget of one CheckHost call.
const (
	diskMaxUsedPercent    = 90.0
	memoryMinAvailPercent = 5.0
	checkBudget           = 5 * time.Second
	checkReachable        = "reachable"
	checkDisk             = "disk"
	checkMemory           = "memory"
	lastOKName            = "tbhb.host_health.last_ok"
	lastAskedName         = "tbhb.host_health.last_asked"
	hostAttribute         = "host"
	checkAttribute        = "check"
	stampUnit             = "s"
	nanosecondsPerSecond  = 1e9
)

// Status is the outcome of one check.
type Status string

// The outcomes of a check.
const (
	StatusOK     Status = "ok"
	StatusFailed Status = "failed"
	StatusStuck  Status = "stuck" // The reading did not finish within the time budget.
)

// Input names the hosts to ask about and the path whose disk is read.
type Input struct {
	Path  string
	Hosts []string
}

// Result holds one status for each check. Reachable is the worst status over the hosts of the input.
type Result struct {
	Reachable Status
	Disk      Status
	Memory    Status
}

// DiskUsage is one reading of a path's file system.
type DiskUsage struct {
	UsedPercent float64
	MountPoint  bool // The path is the root of its file system.
}

// Network is the port that reaches a host.
type Network interface {
	Reach(ctx context.Context, host string) error
}

// Disk is the port that reads the file system of a path.
type Disk interface {
	Usage(path string) (DiskUsage, error)
}

// Memory is the port that reads the share of memory available, in percent.
type Memory interface {
	AvailablePercent() (float64, error)
}

// Checker runs the CheckHost activity and keeps its stamps.
type Checker struct {
	flights  map[string]*flight
	asked    map[string]time.Time
	passedAt map[stampKey]time.Time
	newest   time.Time
	network  Network
	disk     Disk
	memory   Memory
	host     string
	budget   time.Duration
	mu       sync.Mutex
}

type stampKey struct{ host, check string }

// flight is one reading in progress. Calls that need the same reading wait on done.
type flight struct {
	done   chan struct{}
	status Status
}

// NewChecker builds a Checker for this host and registers its two gauges with meter.
func NewChecker(host string, network Network, disk Disk, memory Memory, meter metric.Meter) (*Checker, error) {
	checker := &Checker{
		mu: sync.Mutex{}, budget: checkBudget, newest: time.Time{},
		host: host, network: network, disk: disk, memory: memory,
		flights: map[string]*flight{}, asked: map[string]time.Time{}, passedAt: map[stampKey]time.Time{},
	}

	_, err := meter.Float64ObservableGauge(lastOKName, metric.WithUnit(stampUnit),
		metric.WithFloat64Callback(checker.observeLastOK))
	if err != nil {
		return nil, fmt.Errorf("create %s: %w", lastOKName, err)
	}

	_, err = meter.Float64ObservableGauge(lastAskedName, metric.WithUnit(stampUnit),
		metric.WithFloat64Callback(checker.observeLastAsked))
	if err != nil {
		return nil, fmt.Errorf("create %s: %w", lastAskedName, err)
	}

	return checker, nil
}

// CheckHost runs the three checks and stamps each passing one with the start time the server set.
func (c *Checker) CheckHost(ctx context.Context, input Input) (Result, error) {
	started := activity.GetInfo(ctx).StartedTime
	c.ask(started, input.Hosts)

	ctx, cancel := context.WithTimeout(ctx, c.budget)
	defer cancel()

	var result Result

	var group sync.WaitGroup

	group.Go(func() {
		result.Disk = c.pass(
			ctx,
			checkDisk,
			input.Path,
			c.host,
			started,
			func() Status { return c.readDisk(input.Path) },
		)
	})
	group.Go(func() { result.Memory = c.pass(ctx, checkMemory, "", c.host, started, c.readMemory) })

	statuses := make([]Status, len(input.Hosts))
	for i, host := range input.Hosts {
		group.Go(func() {
			read := func() Status { return c.readReach(ctx, host) }
			statuses[i] = c.pass(ctx, checkReachable, host, host, started, read)
		})
	}

	group.Wait()

	result.Reachable = StatusOK
	for _, status := range statuses {
		if status != StatusOK && (result.Reachable == StatusOK || status == StatusStuck) {
			result.Reachable = status
		}
	}

	return result, nil
}

// pass waits for the reading of one check and stamps host when it passed.
func (c *Checker) pass(ctx context.Context, check, path, host string, started time.Time, read func() Status) Status {
	status := c.await(ctx, check+"\x00"+path, read)
	if status == StatusOK {
		c.mu.Lock()
		defer c.mu.Unlock()

		key := stampKey{host: host, check: check}
		c.passedAt[key] = later(c.passedAt[key], started)
	}

	return status
}

// await joins the reading of key already in flight, or starts one. A reading still running at the end of ctx
// is stuck: a context cannot interrupt it, so it stays in flight and later calls join it.
func (c *Checker) await(ctx context.Context, key string, read func() Status) Status {
	c.mu.Lock()

	running, joined := c.flights[key]
	if !joined {
		running = &flight{done: make(chan struct{}), status: StatusStuck}
		c.flights[key] = running

		go c.finish(key, running, read)
	}
	c.mu.Unlock()

	select {
	case <-running.done:
		c.mu.Lock()
		defer c.mu.Unlock()

		return running.status
	case <-ctx.Done():
		return StatusStuck
	}
}

// finish runs a reading, takes it out of flight and wakes the calls that wait for it.
func (c *Checker) finish(key string, running *flight, read func() Status) {
	status := read()

	c.mu.Lock()
	delete(c.flights, key)

	running.status = status

	c.mu.Unlock()
	close(running.done)
}

func (c *Checker) readReach(ctx context.Context, host string) Status {
	if c.network.Reach(ctx, host) != nil {
		return StatusFailed
	}

	return StatusOK
}

func (c *Checker) readDisk(path string) Status {
	usage, err := c.disk.Usage(path)
	if err != nil || !usage.MountPoint || usage.UsedPercent >= diskMaxUsedPercent {
		return StatusFailed
	}

	return StatusOK
}

func (c *Checker) readMemory() Status {
	available, err := c.memory.AvailablePercent()
	if err != nil || available < memoryMinAvailPercent {
		return StatusFailed
	}

	return StatusOK
}

// ask records the hosts of the newest input. An older input leaves the record alone.
func (c *Checker) ask(started time.Time, hosts []string) {
	c.mu.Lock()
	defer c.mu.Unlock()

	if started.Before(c.newest) {
		return
	}

	c.newest, c.asked = started, map[string]time.Time{}
	for _, host := range hosts {
		c.asked[host] = started
	}

	for key := range c.passedAt {
		if key.host != c.host && !slices.Contains(hosts, key.host) {
			delete(c.passedAt, key)
		}
	}
}

func (c *Checker) observeLastOK(_ context.Context, observer metric.Float64Observer) error {
	c.mu.Lock()
	defer c.mu.Unlock()

	for key, stamp := range c.passedAt {
		observer.Observe(seconds(stamp), metric.WithAttributes(
			attribute.String(hostAttribute, key.host), attribute.String(checkAttribute, key.check),
		))
	}

	return nil
}

func (c *Checker) observeLastAsked(_ context.Context, observer metric.Float64Observer) error {
	c.mu.Lock()
	defer c.mu.Unlock()

	for host, stamp := range c.asked {
		observer.Observe(seconds(stamp), metric.WithAttributes(attribute.String(hostAttribute, host)))
	}

	return nil
}

func later(a, b time.Time) time.Time {
	if b.After(a) {
		return b
	}

	return a
}

func seconds(stamp time.Time) float64 {
	return float64(stamp.UnixNano()) / nanosecondsPerSecond
}
