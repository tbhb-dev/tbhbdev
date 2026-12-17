// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"cmp"
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net/netip"
	"os"
	"path/filepath"

	"go.yaml.in/yaml/v3"

	"go.tbhb.dev/tbhbdev/factory/dispatcher/internal/adapters/httpserver"
	"go.tbhb.dev/tbhbdev/factory/dispatcher/internal/adapters/jetstream"
	"go.tbhb.dev/tbhbdev/factory/dispatcher/internal/adapters/temporal"
	"go.tbhb.dev/tbhbdev/factory/dispatcher/internal/domain/route"
)

var errMode = errors.New("TBHBDEV_DISPATCHER_MODE must be off or live, and live mode needs a NATS URL")

func serve(ctx context.Context, addr netip.AddrPort, getenv func(string) string) error {
	get := func(key string) string { return getenv("TBHBDEV_DISPATCHER_" + key) }
	mode, url := get("MODE"), get("NATS_URL")

	if mode == "" || mode == "off" {
		return serveHealth(ctx, addr)
	}

	if mode != "live" || url == "" {
		return errMode
	}

	data, err := os.ReadFile(filepath.Clean(get("RULES_FILE")))
	if err != nil {
		return fmt.Errorf("open dispatcher rules: %w", err)
	}

	var table struct {
		Rules      []route.Rule `yaml:"rules"`
		PlanEvents bool         `yaml:"plan_events"` //nolint:tagliatelle // Match the routing table.
	}

	err = yaml.Unmarshal(data, &table)
	if err != nil {
		return fmt.Errorf("read dispatcher rules: %w", err)
	}

	rpc, closeRPC, err := temporal.Connect(ctx, get)
	if err != nil {
		return fmt.Errorf("configure Temporal: %w", err)
	}
	defer closeRPC()

	var dispatcher route.Dispatcher

	dispatcher.Temporal, dispatcher.Log, dispatcher.Live = rpc, slog.Default(), true
	dispatcher.Rules, dispatcher.PlanEvents = table.Rules, table.PlanEvents

	stop, err := jetstream.Start(ctx, url, get("NATS_CREDS_FILE"), cmp.Or(get("CONSUMER"), "dispatcher"), dispatcher)
	if err != nil {
		return fmt.Errorf("configure dispatcher: %w", err)
	}
	defer stop()

	return serveHealth(ctx, addr)
}

func serveHealth(ctx context.Context, addr netip.AddrPort) error {
	err := httpserver.Serve(ctx, addr)
	if err != nil {
		return fmt.Errorf("serve health probes: %w", err)
	}

	return nil
}
