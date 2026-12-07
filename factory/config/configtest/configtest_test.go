// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package configtest_test

import (
	"testing"

	"go.tbhb.dev/tbhbdev/factory/config"
	"go.tbhb.dev/tbhbdev/factory/config/configtest"
)

const timeoutKey = "cli.github_timeout"

func TestSnapshotDefaults(t *testing.T) {
	t.Parallel()

	snapshot := configtest.Snapshot(t)

	got, ok := snapshot.Get(timeoutKey)
	if !ok || got.Origin != (config.Origin{Layer: config.LayerDefaults, Source: "schema"}) {
		t.Fatalf("Get(%q) = %+v, %v; want a schema default", timeoutKey, got, ok)
	}
}

func TestSnapshotOverrides(t *testing.T) {
	t.Parallel()

	const wantTimeout = 90

	snapshot := configtest.Snapshot(t,
		config.Input{Layer: config.LayerUser, Source: "user.toml", Values: map[string]any{timeoutKey: 60}},
		config.Input{Layer: config.LayerFlags, Source: "--timeout", Values: map[string]any{timeoutKey: wantTimeout}},
	)
	want := config.Value{
		Value:  wantTimeout,
		Origin: config.Origin{Layer: config.LayerFlags, Source: "--timeout"},
		Secret: false,
	}

	if got, ok := snapshot.Get(timeoutKey); !ok || got != want {
		t.Errorf("Get(%q) = %+v, %v; want %+v", timeoutKey, got, ok, want)
	}
}
