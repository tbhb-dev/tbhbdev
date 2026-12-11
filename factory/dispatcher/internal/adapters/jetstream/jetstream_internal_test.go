// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package jetstream

import (
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/nats-io/nats-server/v2/server"
	"github.com/nats-io/nats.go"

	natsjs "github.com/nats-io/nats.go/jetstream"

	"go.tbhb.dev/tbhbdev/factory/dispatcher/internal/domain/derive"
	"go.tbhb.dev/tbhbdev/factory/dispatcher/internal/domain/route"
)

const startTimeout = 10 * time.Second

const notification = `{"receiver":"dispatcher",
"alerts":[{"fingerprint":"aa11"},{"fingerprint":"bb22"},{"fingerprint":"cc33"}]}`

// parkedConn starts a JetStream server and connects to it.
func parkedConn(t *testing.T) *nats.Conn {
	t.Helper()

	conf := filepath.Join(t.TempDir(), "server.conf")

	err := os.WriteFile(conf, []byte("port: -1\njetstream: {store_dir: \""+t.TempDir()+"\"}\n"), 0o600)
	if err != nil {
		panic(err)
	}

	opts, err := server.ProcessConfigFile(conf)
	if err != nil {
		panic(err)
	}

	srv, err := server.NewServer(opts)
	if err != nil {
		panic(err)
	}

	go srv.Start()

	t.Cleanup(srv.Shutdown)

	if !srv.ReadyForConnections(startTimeout) {
		t.Fatal("server not ready")
	}

	conn, err := nats.Connect(srv.ClientURL())
	if err != nil {
		panic(err)
	}

	t.Cleanup(conn.Close)

	return conn
}

func TestListFiltersByRuleAndReadsTheRedactedError(t *testing.T) {
	t.Parallel()

	bus, err := natsjs.New(parkedConn(t))
	if err != nil {
		panic(err)
	}

	_, err = bus.CreateStream(t.Context(), natsjs.StreamConfig{Name: stream, Subjects: []string{"parked.>"}})
	if err != nil {
		panic(err)
	}

	for subject, reason := range map[string]string{
		"parked.dispatcher.12.pr-activity": `{"error":"temporal rejected the call"}`,
		"parked.dispatcher.7.picker":       `{"error":"workflow ID could not be built"}`,
		"parked.dispatcher.9.picker":       `{"error":"temporal rejected the call"}`,
	} {
		_, err = bus.Publish(t.Context(), subject, []byte(reason))
		if err != nil {
			t.Fatal(err)
		}
	}

	picker, err := list(t.Context(), bus, "picker")
	if err != nil {
		t.Fatal(err)
	}

	want := []route.ParkRecord{
		{Seq: 7, Rule: "picker", Error: "workflow ID could not be built"},
		{Seq: 9, Rule: "picker", Error: "temporal rejected the call"},
	}
	if len(picker) != len(want) || picker[0] != want[0] || picker[1] != want[1] {
		t.Fatalf("list picker = %v, want %v", picker, want)
	}

	all, err := list(t.Context(), bus, "")
	if err != nil {
		t.Fatal(err)
	}

	if len(all) != len(want)+1 || all[2].Rule != "pr-activity" || all[2].Seq != 12 {
		t.Fatalf("list all = %v, want three records in sequence order", all)
	}
}

func TestPublisherStoresEachAlertOnce(t *testing.T) {
	t.Parallel()

	bus, err := natsjs.New(parkedConn(t))
	if err != nil {
		panic(err)
	}

	events, err := bus.CreateStream(t.Context(), natsjs.StreamConfig{Name: "EVENTS", Subjects: []string{"events.>"}})
	if err != nil {
		panic(err)
	}

	parent := derive.Parent{
		Provider:    "grafana",
		Name:        "alert",
		Delivery:    "gf-1",
		Traceparent: "",
		Payload:     []byte(notification),
		Seq:         7,
	}

	// The second run is a repeat after a crash: every message is a duplicate.
	for range 2 {
		err = derive.Publish(t.Context(), parent, Publisher(bus))
		if err != nil {
			t.Fatal(err)
		}
	}

	info, err := events.Info(t.Context())
	if err != nil {
		panic(err)
	}

	if info.State.Msgs != 3 {
		t.Fatalf("stream holds %d messages", info.State.Msgs)
	}

	stored, err := events.GetLastMsgForSubject(t.Context(), "events.derived.grafana_alert")
	if err != nil {
		panic(err)
	}

	if got := stored.Header.Get("Event-Delivery"); got != "gf-1.cc33" {
		t.Fatalf("last message %q", got)
	}
}
