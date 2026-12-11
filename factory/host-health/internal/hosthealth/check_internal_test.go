// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"context"
	"errors"
	"fmt"
	"sync/atomic"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
	"go.opentelemetry.io/otel/sdk/metric"
	"go.opentelemetry.io/otel/sdk/metric/metricdata"
	"go.temporal.io/sdk/testsuite"
)

const dataPath = "/data"

var errDown = errors.New("down")

type fakeNetwork struct{ down map[string]bool }

func (n fakeNetwork) Reach(_ context.Context, host string) error {
	if n.down[host] {
		return errDown
	}

	return nil
}

type fakeDisk struct {
	block   chan struct{} // A reading waits on it while it is open.
	usage   DiskUsage
	started atomic.Int32
}

func (d *fakeDisk) Usage(string) (DiskUsage, error) {
	d.started.Add(1)

	if d.block != nil {
		<-d.block
	}

	return d.usage, nil
}

type fakeMemory float64

func (m fakeMemory) AvailablePercent() (float64, error) { return float64(m), nil }

type rig struct {
	checker *Checker
	reader  *metric.ManualReader
	call    func(Input) (Result, error)
}

func newRig(t *testing.T, network Network, disk Disk, memory Memory) *rig {
	t.Helper()

	reader := metric.NewManualReader()
	provider := metric.NewMeterProvider(metric.WithReader(reader))
	checker, err := NewChecker(testHost, network, disk, memory, provider.Meter("t"))
	require.NoError(t, err)

	checker.budget = 200 * time.Millisecond

	var suite testsuite.WorkflowTestSuite

	env := suite.NewTestActivityEnvironment()
	env.RegisterActivity(checker.CheckHost)

	return &rig{checker: checker, reader: reader, call: func(in Input) (Result, error) {
		encoded, executeErr := env.ExecuteActivity(checker.CheckHost, in)
		if executeErr != nil {
			return Result{}, fmt.Errorf("execute CheckHost: %w", executeErr)
		}

		var result Result

		return result, encoded.Get(&result)
	}}
}

// gauges returns each gauge by name as its unit and its values by attribute set.
func (r *rig) gauges(t *testing.T) map[string]map[string]float64 {
	t.Helper()

	var collected metricdata.ResourceMetrics
	require.NoError(t, r.reader.Collect(t.Context(), &collected))

	out := map[string]map[string]float64{}

	for _, scope := range collected.ScopeMetrics {
		for _, one := range scope.Metrics {
			require.Equal(t, "s", one.Unit, one.Name)

			values := map[string]float64{}
			gauge, isGauge := one.Data.(metricdata.Gauge[float64])
			require.True(t, isGauge, one.Name)

			for _, point := range gauge.DataPoints {
				host, _ := point.Attributes.Value("host")
				check, _ := point.Attributes.Value("check")
				values[host.AsString()+"/"+check.AsString()] = point.Value
			}

			out[one.Name] = values
		}
	}

	return out
}

func TestCheckHostThresholds(t *testing.T) {
	t.Parallel()

	for name, test := range map[string]struct {
		want   Result
		disk   DiskUsage
		memory float64
	}{
		"inside the limits":      {Result{StatusOK, StatusOK, StatusOK}, DiskUsage{89.9, true}, 5},
		"disk at the limit":      {Result{StatusOK, StatusFailed, StatusOK}, DiskUsage{90, true}, 5},
		"memory under the limit": {Result{StatusOK, StatusOK, StatusFailed}, DiskUsage{89.9, true}, 4.9},
		"off a mount point":      {Result{StatusOK, StatusFailed, StatusOK}, DiskUsage{1, false}, 50},
		"a host that is down":    {Result{StatusFailed, StatusOK, StatusOK}, DiskUsage{1, true}, 50},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			down := map[string]bool{}
			hosts := []string{"a"}

			if test.want.Reachable == StatusFailed {
				down["a"] = true
			}

			one := newRig(
				t,
				fakeNetwork{down},
				&fakeDisk{usage: test.disk, block: nil, started: atomic.Int32{}},
				fakeMemory(test.memory),
			)

			result, err := one.call(Input{Hosts: hosts, Path: dataPath})
			require.NoError(t, err)
			require.Equal(t, test.want, result)

			stamped := one.gauges(t)[lastOKName]
			require.Equal(t, test.want.Disk == StatusOK, hasStamp(stamped, testHost+"/disk"))
			require.Equal(t, test.want.Memory == StatusOK, hasStamp(stamped, testHost+"/memory"))
			require.Equal(t, test.want.Reachable == StatusOK, hasStamp(stamped, "a/reachable"))
		})
	}
}

func hasStamp(values map[string]float64, key string) bool {
	_, found := values[key]

	return found
}

func TestDiskChecksEachConfiguredMount(t *testing.T) {
	t.Parallel()

	notMounted := t.TempDir()
	for _, paths := range []systemDisk{{notMounted, "/"}, {"/", notMounted}} {
		usage, err := paths.Usage("/")
		require.NoError(t, err)
		require.False(t, usage.MountPoint)
	}
}

func TestGaugesFollowTheNewestInput(t *testing.T) {
	t.Parallel()

	one := newRig(
		t,
		fakeNetwork{nil},
		&fakeDisk{usage: DiskUsage{1, true}, block: nil, started: atomic.Int32{}},
		fakeMemory(50),
	)
	before := time.Now()

	_, err := one.call(Input{Hosts: []string{"a", "b"}, Path: dataPath})
	require.NoError(t, err)

	gauges := one.gauges(t)
	require.Len(t, gauges[lastAskedName], 2)
	require.Len(t, gauges[lastOKName], 4)

	for _, stamp := range gauges[lastOKName] {
		require.InDelta(t, float64(before.UnixNano())/1e9, stamp, 5)
	}

	_, err = one.call(Input{Hosts: []string{"a"}, Path: dataPath})
	require.NoError(t, err)

	gauges = one.gauges(t)
	require.Len(t, gauges[lastAskedName], 1)
	require.True(t, hasStamp(gauges[lastAskedName], "a/"))
	require.False(t, hasStamp(gauges[lastOKName], "b/reachable"))
	require.True(t, hasStamp(gauges[lastOKName], "a/reachable"))
	require.True(t, hasStamp(gauges[lastOKName], testHost+"/disk"))
}

func TestStuckReadingStartsOnceAndGetsNoStamp(t *testing.T) {
	t.Parallel()

	disk := &fakeDisk{usage: DiskUsage{1, true}, block: make(chan struct{}), started: atomic.Int32{}}
	one := newRig(t, fakeNetwork{nil}, disk, fakeMemory(50))

	t.Cleanup(func() { close(disk.block) })

	for range 2 {
		started := time.Now()
		result, err := one.call(Input{Hosts: []string{"a"}, Path: dataPath})
		require.NoError(t, err)
		require.Equal(t, Result{StatusOK, StatusStuck, StatusOK}, result)
		require.Less(t, time.Since(started), checkBudget)
	}

	require.EqualValues(t, 1, disk.started.Load())
	require.False(t, hasStamp(one.gauges(t)[lastOKName], testHost+"/disk"))
}
