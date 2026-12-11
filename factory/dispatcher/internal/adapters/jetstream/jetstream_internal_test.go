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

	"go.tbhb.dev/tbhbdev/factory/dispatcher/internal/domain/route"
)

const startTimeout = 10 * time.Second

// parkedBus starts a JetStream server with an empty PARKED stream.
func parkedBus(t *testing.T) natsjs.JetStream { //nolint:ireturn // the code under test takes the interface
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

	bus, err := natsjs.New(conn)
	if err != nil {
		panic(err)
	}

	_, err = bus.CreateStream(t.Context(), natsjs.StreamConfig{Name: stream, Subjects: []string{"parked.>"}})
	if err != nil {
		panic(err)
	}

	return bus
}

func TestListFiltersByRuleAndReadsTheRedactedError(t *testing.T) {
	t.Parallel()

	bus := parkedBus(t)

	for subject, reason := range map[string]string{
		"parked.dispatcher.12.pr-activity": `{"error":"temporal rejected the call"}`,
		"parked.dispatcher.7.picker":       `{"error":"workflow ID could not be built"}`,
		"parked.dispatcher.9.picker":       `{"error":"temporal rejected the call"}`,
	} {
		_, err := bus.Publish(t.Context(), subject, []byte(reason))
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
